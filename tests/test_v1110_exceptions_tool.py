"""v1.11.0 - CTDMS Junior's `exceptions` tool (every kind of exception in a date range) and the dashboard card."""
from datetime import timedelta

from sqlalchemy import select

from app.models import CaseScan, DispatchCase, DispatchException, Invoice, InvoiceStatus as S, Transporter, User
from app.osai.registry import REGISTRY, Context
from app.models.base import utcnow
from app.services.utils import local_today
from tests.helpers import make_invoice


def _user(db, name):
    return db.scalar(select(User).where(User.username == name))


def _run(db, username, **kw):
    ctx = Context(db=db, user=_user(db, username), today=local_today(), screen={})
    return REGISTRY["exceptions"].fn(ctx, **kw)


def _case(db, inv, code):
    c = DispatchCase(case_code=code, invoice_id=inv.id, seq_in_invoice=1, seq_in_consignment=1, consignment_total=1)
    db.add(c)
    db.commit()
    return c


def _scan(db, case, code, result, user, minutes=0, station="loading"):
    db.add(CaseScan(case_id=case.id, scanned_code=code, result=result, scanned_by_id=user.id, station=station,
                    scanned_at=utcnow() + timedelta(minutes=minutes)))
    db.commit()


def test_counts_by_type_and_top_cases(db, api):
    inv = make_invoice(api("admin"), customer="C-VDP01", boxes=3)
    row = db.get(Invoice, inv["id"])
    row.exception_code = "RATE_MISSING"
    admin = _user(db, "admin")
    case = _case(db, row, f"9{row.id:011d}"[-12:])
    _scan(db, case, "REFUSE-1", "NOT_PRINTED", admin)
    db.add(DispatchException(kind="BOX_COUNT", invoice_id=row.id, reason="2 cartons short", user_id=admin.id))
    db.commit()
    r = _run(db, "admin", invoice_no=row.invoice_no)
    assert r["total"] == 3 and r["pending"] == 2   # the decided dispatch exception has no gate pass left to wait for
    assert {g["kind"]: g["count"] for g in r["groups"]} == {"scan_refused": 1, "dispatch_exception": 1,
                                                            "invoice_exception": 1}
    assert r["summary"][0]["by"] == "admin" and sum(r["history"][i]["count"] for i in range(len(r["history"]))) == 3
    assert len(r["items"]) == 3 and all(c["url"].startswith("/") and c["invoice_no"] == row.invoice_no for c in r["items"])
    assert {c["kind"] for c in r["items"]} == {"scan_refused", "dispatch_exception", "invoice_exception"}
    assert _run(db, "admin", invoice_no=row.invoice_no, kind="scan_refused")["total"] == 1
    assert r["_sources"]


def test_what_next_finds_a_later_ok_scan(db, api):
    row = db.get(Invoice, make_invoice(api("admin"), customer="C-VDP01", boxes=2)["id"])
    guard = _user(db, "gate.raipur")
    case = _case(db, row, f"8{row.id:011d}"[-12:])
    _scan(db, case, "CODE-FIXED", "NOT_PRINTED", guard, minutes=0)
    _scan(db, case, "CODE-FIXED", "OK", guard, minutes=5)
    _scan(db, case, "CODE-OPEN", "DUPLICATE", guard, minutes=1)
    r = _run(db, "admin", invoice_no=row.invoice_no)
    by_why = {c["why"].split(" (")[0]: c for c in r["items"]}
    assert by_why["label not printed yet"]["next"].startswith("scanned OK at") and "gate.raipur" in by_why["label not printed yet"]["next"]
    assert by_why["label not printed yet"]["open"] is False
    assert by_why["scanned twice"]["next"] == "not fixed yet" and r["pending"] == 1


def test_no_lr_transporter_is_not_lr_missing(db, api):
    for code, no_lr in (("EX-NORM", False), ("EX-NOLR", True)):
        t = db.scalar(select(Transporter).where(Transporter.code == code))
        if not t:
            t = Transporter(code=code, name=f"{code} Roadways", payment_mode="TBB", is_active=True)
            db.add(t)
        t.no_lr = no_lr
        db.commit()
        row = db.get(Invoice, make_invoice(api("admin"), customer="C-VDP01", boxes=3)["id"])
        row.status, row.transporter_id, row.dispatch_date, row.lr_no = S.DISPATCHED, t.id, local_today(), None
        db.commit()
        r = _run(db, "admin", invoice_no=row.invoice_no, kind="lr_missing")
        assert r["total"] == (0 if no_lr else 1)
        if not no_lr:
            assert r["items"][0]["next"].startswith("LR still missing")


def test_another_depot_does_not_see_the_case(db, api):
    row = db.get(Invoice, make_invoice(api("admin"), customer="C-VDP01", boxes=3)["id"])
    row.exception_code = "BOXES_MISSING"
    db.commit()
    assert _run(db, "admin", invoice_no=row.invoice_no)["total"] == 1
    assert _run(db, "cfa.raipur", invoice_no=row.invoice_no)["total"] == 1
    assert _run(db, "operator.bilaspur", invoice_no=row.invoice_no)["total"] == 0


def test_dashboard_card_renders_for_a_manager(db, api, web):
    row = db.get(Invoice, make_invoice(api("admin"), customer="C-VDP01", boxes=3)["id"])
    row.exception_code = "RATE_MISSING"
    db.commit()
    for who in ("cfa.raipur", "admin"):
        r = web(who).get("/")
        assert r.status_code == 200 and "Open exceptions" in r.text and f"/invoices/{row.id}" in r.text
    assert "Open exceptions" not in web("operator.raipur").get("/").text
