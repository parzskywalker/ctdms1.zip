"""v1.9 step 4: change the garage of a Garage Pawati (24 h rule, rate choice) and correct an invoice."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import (
    AuditLog, DispatchAllocation, DispatchException, DispatchSlip, GaragePawati, Invoice, Transporter, User, utcnow,
)
from app.services import correction_service as crs
from app.services.errors import BusinessError
from tests.conftest import WebClient
from tests.helpers import make_invoice
from tests.test_rbac import _token_client
from tests.test_v17_phase3 import _loc, _slip_of, _transporter, world  # noqa: F401
from tests.test_v17_phase4 import db  # noqa: F401
from tests.test_v17_phase6 import _inv, _local, _pawatis


def _user(db, name):
    return db.scalar(select(User).where(User.username == name))


def _trip(db, world, boxes=4):  # noqa: F811
    """One invoice to P3-TR (100 per carton) on a local-auto trip -> one Pawati."""
    inv = _inv(_token_client("admin"), "P3-TOWN", boxes, "C-VDP01")
    sid = _slip_of(_local(WebClient("admin"), [inv], {0: str(world["tr"].id)}, db))
    assert sid
    db.expire_all()
    return inv["id"], sid, _pawatis(db, sid)[0]


def _tr3(db):
    return _transporter(db, "P3-TR3", "P3 Closed Garage Neighbour")   # no rate card at all


def test_change_garage_within_24h_needs_no_reason_new_rate(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    dm = _user(db, "cfa.raipur")
    crs.change_garage(db, dm, p, world["tr2"].id, "NEW")        # P3-TR2 charges 110 to the town; no reason, gate pass not out
    db.flush()
    db.expire_all()
    p = db.get(GaragePawati, p.id)
    inv = db.get(Invoice, inv_id)
    a = db.scalar(select(DispatchAllocation).where(DispatchAllocation.slip_id == sid))
    assert p.receiving_transporter_id == world["tr2"].id and a.receiving_transporter_id == world["tr2"].id
    assert a.rate_per_case == Decimal("110.00") and a.freight == Decimal("440.00") and p.freight == Decimal("440.00")
    assert inv.transporter_id == world["tr2"].id and inv.freight_amount == Decimal("440.00")   # LR Pending now waits for TR2
    assert p.snapshot["garage"] == "P3 Roadways" and p.snapshot["changed_from"]["garage"] == "P3 Transport"
    slip = db.get(DispatchSlip, sid)
    assert slip.freight_total == Decimal("440.00") and slip.snapshot["receivers"][0]["name"] == "P3 Roadways"
    assert slip.snapshot["groups"][0]["invoices"][0]["freight"] == "440.00"
    assert db.scalar(select(DispatchException.id).where(DispatchException.slip_id == sid,
                                                        DispatchException.kind == "GARAGE_CHANGE"))
    log = db.scalar(select(AuditLog).where(AuditLog.action == "PAWATI_GARAGE_CHANGED", AuditLog.record_id == str(p.id)))
    assert (log.old_value, log.new_value) == ("P3 Transport", "P3 Roadways") and log.details["rate_choice"] == "NEW"
    db.commit()
    page = WebClient("cfa.raipur").get(f"/gatepass/{sid}").text
    assert "changed from P3 Transport" in page and "Change garage" in page


def test_change_garage_message_names_the_new_garage(db, world):  # noqa: F811
    """v1.9.4: the green message said 'from OSHO EXPRESS to OSHO EXPRESS' (the Pawati still held the old garage)."""
    _, sid, p = _trip(db, world)
    db.commit()
    page = WebClient("cfa.raipur").post(f"/pawati/{p.id}/change-garage",
                                        data={"transporter_id": str(world["tr2"].id), "rate_choice": "NEW"}).text
    assert "garage changed from P3 Transport to P3 Roadways" in page


def test_keep_old_rate_and_typed_rate_when_new_garage_has_none(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    dm = _user(db, "cfa.raipur")
    tr3 = _tr3(db)
    with pytest.raises(BusinessError, match="no rate"):
        crs.change_garage(db, dm, p, tr3.id, "NEW")
    crs.change_garage(db, dm, p, tr3.id, "NEW", manual_rate="95")      # typed on the same form
    assert db.scalar(select(DispatchAllocation.freight).where(DispatchAllocation.slip_id == sid)) == Decimal("380.00")
    crs.change_garage(db, dm, p, world["tr2"].id, "KEEP")              # keep the rate it had now (95)
    a = db.scalar(select(DispatchAllocation).where(DispatchAllocation.slip_id == sid))
    assert a.rate_per_case == Decimal("95.00") and a.receiving_transporter_id == world["tr2"].id


def test_reason_is_needed_only_after_24_hours(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    dm = _user(db, "cfa.raipur")
    slip = db.get(DispatchSlip, sid)
    slip.gate_out_at = utcnow() - timedelta(hours=3)
    crs.change_garage(db, dm, p, world["tr2"].id, "NEW")                # 3 h after gate-out: no reason
    slip.gate_out_at = utcnow() - timedelta(hours=30)
    with pytest.raises(BusinessError, match="24 hours"):
        crs.change_garage(db, dm, p, world["tr"].id, "NEW")
    with pytest.raises(BusinessError, match="24 hours"):
        crs.change_garage(db, dm, p, world["tr"].id, "NEW", reason="abc")
    crs.change_garage(db, dm, p, world["tr"].id, "NEW", reason="Garage shut, auto went elsewhere")
    log = db.scalar(select(AuditLog).where(AuditLog.action == "PAWATI_GARAGE_CHANGED").order_by(AuditLog.id.desc()))
    assert log.reason == "Garage shut, auto went elsewhere" and log.new_value == "P3 Transport"


def test_refused_when_lr_entered_and_for_operator(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    with pytest.raises(BusinessError, match="Depot Manager"):
        crs.change_garage(db, _user(db, "operator.raipur"), p, world["tr2"].id, "NEW")
    db.get(Invoice, inv_id).lr_no = "LR-777"
    with pytest.raises(BusinessError, match="clear the LR first"):
        crs.change_garage(db, _user(db, "cfa.raipur"), p, world["tr2"].id, "NEW")
    db.rollback()
    assert WebClient("operator.raipur").get(f"/gatepass/{sid}").text.count("/change-garage") == 0


def test_correct_invoice_number_refresh_and_reprint_links(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    inv = db.get(Invoice, inv_id)
    old = inv.invoice_no
    new = old[:-1] + ("9" if old[-1] != "9" else "8")
    dm = _user(db, "cfa.raipur")
    with pytest.raises(BusinessError, match="reason"):
        crs.correct_invoice(db, dm, inv, invoice_no=new, customer_id=None, invoice_date=None, reason="x")
    crs.correct_invoice(db, dm, inv, invoice_no=new, customer_id=None, invoice_date=None, reason="Typed wrong digit")
    db.flush()
    db.expire_all()
    slip, p = db.get(DispatchSlip, sid), db.get(GaragePawati, p.id)
    assert slip.snapshot["groups"][0]["invoices"][0]["invoice_no"] == new and slip.snapshot["invoice_no"] == new
    assert p.bill_nos == new
    log = db.scalar(select(AuditLog).where(AuditLog.action == "INVOICE_CORRECTED", AuditLog.record_id == str(inv_id)))
    assert (log.field, log.old_value, log.new_value, log.reason) == ("invoice_no", old, new, "Typed wrong digit")
    links = crs.reprint_links(db, db.get(Invoice, inv_id))
    assert links["gatepass"] == f"/gatepass/{sid}" and links["labels"] == f"/gatepass/{sid}/labels?show=all"


def test_correct_invoice_duplicate_refused_and_customer_changed_in_snapshot(db, world):  # noqa: F811
    a = make_invoice(_token_client("admin"), customer="C-VDP01", boxes=2)
    b = make_invoice(_token_client("admin"), customer="C-VDP01", boxes=2)
    ia, ib = db.get(Invoice, a["id"]), db.get(Invoice, b["id"])
    dm = _user(db, "cfa.raipur")
    with pytest.raises(BusinessError, match="already exists"):
        crs.correct_invoice(db, dm, ia, invoice_no=ib.invoice_no, customer_id=None, invoice_date=None, reason="same number")
    db.rollback()
    inv_id, sid, p = _trip(db, world)
    from app.models import Customer
    other = db.scalar(select(Customer).where(Customer.code == "C-MET01"))
    crs.correct_invoice(db, dm, db.get(Invoice, inv_id), invoice_no=db.get(Invoice, inv_id).invoice_no,
                        customer_id=other.id, invoice_date=None, reason="Wrong customer typed")
    db.expire_all()
    slip, p = db.get(DispatchSlip, sid), db.get(GaragePawati, p.id)
    assert slip.snapshot["groups"][0]["customer"]["code"] == "C-MET01" and p.customer_id == other.id
    inv = db.get(Invoice, inv_id)
    assert inv.location.code == "RPR"  # v1.11.1: the area follows the new customer
    assert slip.snapshot["groups"][0]["location"]["code"] == "RPR" and p.snapshot["to_place"] == inv.location.name
    assert db.scalar(select(AuditLog).where(AuditLog.record_id == inv_id, AuditLog.field == "location"))


def test_correct_customer_before_gatepass_moves_area(db, world):  # noqa: F811
    from app.models import Customer
    inv = db.get(Invoice, make_invoice(_token_client("admin"), customer="C-VDP01", boxes=2)["id"])
    assert inv.location.code == "BSP"
    other = db.scalar(select(Customer).where(Customer.code == "C-MET01"))
    changed = crs.correct_invoice(db, _user(db, "cfa.raipur"), inv, invoice_no=inv.invoice_no, customer_id=other.id,
                                  invoice_date=None, reason="Wrong customer typed")
    db.commit()
    db.expire_all()
    assert changed == ["customer", "location"] and db.get(Invoice, inv.id).location.code == "RPR"


def test_after_dispatch_only_admin_corrects(db, world):  # noqa: F811
    from app.models import InvoiceStatus
    inv_id, sid, p = _trip(db, world)
    inv = db.get(Invoice, inv_id)
    inv.status = InvoiceStatus.DISPATCHED
    with pytest.raises(BusinessError, match="Administrator"):
        crs.correct_invoice(db, _user(db, "cfa.raipur"), inv, invoice_no=inv.invoice_no + "X", customer_id=None,
                            invoice_date=None, reason="late fix")
    crs.correct_invoice(db, _user(db, "admin"), inv, invoice_no=inv.invoice_no + "X", customer_id=None,
                        invoice_date=None, reason="late fix")
    assert inv.invoice_no.endswith("X")
    db.rollback()


def test_correct_invoice_screen_offers_reprint(db, world):  # noqa: F811
    inv_id, sid, p = _trip(db, world)
    inv = db.get(Invoice, inv_id)
    new = inv.invoice_no + "Z"
    db.commit()
    w = WebClient("cfa.raipur")
    assert "Correct invoice" in w.get(f"/invoices/{inv_id}").text
    assert "Correct invoice" not in WebClient("operator.raipur").get(f"/invoices/{inv_id}").text
    w.post(f"/invoices/{inv_id}/correct", data={"invoice_no": new, "customer_id": str(inv.customer_id),
                                                "invoice_date": inv.invoice_date.isoformat(), "reason": "Typing mistake"})
    page = w.get(f"/invoices/{inv_id}?corrected=1").text
    assert "Reprint labels" in page and "Reprint gate pass" in page and new in page and "corrected - see History" in page


def test_correct_customer_releases_old_area_hold(db, world):  # noqa: F811
    from app.models import Customer
    inv = db.get(Invoice, make_invoice(_token_client("admin"), customer="C-VDP01", boxes=2)["id"])
    inv.exception_code, inv.exception_reason, inv.status = "AREA_MISMATCH", "The file says X, but Vardaan ...", "EXCEPTION"
    db.commit()
    other = db.scalar(select(Customer).where(Customer.code == "C-MET01"))
    crs.correct_invoice(db, _user(db, "cfa.raipur"), inv, invoice_no=inv.invoice_no, customer_id=other.id,
                        invoice_date=None, reason="Wrong customer typed")
    db.commit()
    db.expire_all()
    inv = db.get(Invoice, inv.id)
    assert inv.location.code == "RPR" and inv.exception_code is None and inv.status != "EXCEPTION"
