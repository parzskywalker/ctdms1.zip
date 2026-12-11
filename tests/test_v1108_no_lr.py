"""v1.10.8 - a transporter marked "No LR" never waits in LR Pending; it stays a normal transporter."""
from sqlalchemy import select

from app.models import AuditLog, Invoice, InvoiceStatus as S, Transporter, User
from app.services.dashboard import ops_dashboard_data
from app.services.utils import local_today
from tests.conftest import WebClient
from tests.helpers import make_invoice
from tests.test_rbac import _token_client


def _transporter(db, code, name, no_lr):
    t = db.scalar(select(Transporter).where(Transporter.code == code))
    if not t:
        t = Transporter(code=code, name=name, payment_mode="TBB", is_active=True)
        db.add(t)
    t.no_lr = no_lr
    db.commit()
    return t


def _dispatched(db, api, tr):
    inv = make_invoice(api, customer="C-VDP01", boxes=3)
    row = db.get(Invoice, inv["id"])
    row.status, row.transporter_id, row.dispatch_date, row.lr_no = S.DISPATCHED, tr.id, local_today(), None
    db.commit()
    return row


def test_no_lr_transporter_invoices_never_wait_for_an_lr(db):
    api = _token_client("admin")
    normal = _transporter(db, "NL-NORM", "NL Normal Roadways", False)
    nolr = _transporter(db, "NL-LOCAL", "NL Local Raipur", True)
    a, b = _dispatched(db, api, normal), _dispatched(db, api, nolr)
    admin = db.scalar(select(User).where(User.username == "admin"))
    page = WebClient("admin").get("/gatepass/lr-pending").text
    assert a.invoice_no in page and b.invoice_no not in page
    assert b.invoice_no not in WebClient("admin").get(f"/gatepass/lr-pending?transporter_id={nolr.id}").text
    with_flag = ops_dashboard_data(db, admin)["kpi"]["lr_pending"]
    nolr.no_lr = False
    db.commit()
    assert ops_dashboard_data(db, admin)["kpi"]["lr_pending"] == with_flag + 1
    nolr.no_lr = True
    db.commit()


def test_master_form_saves_no_lr_and_audits_it(db):
    t = _transporter(db, "NL-FORM", "NL Form Carrier", False)
    w = WebClient("admin")
    assert 'name="no_lr"' in w.get(f"/masters/transporters/{t.id}").text
    r = w.post("/masters/transporters/save", {"id": str(t.id), "code": t.code, "name": t.name,
                                              "payment_mode": "TBB", "no_lr": "on", "is_active": "on"})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Transporter, t.id).no_lr is True
    assert db.scalar(select(AuditLog).where(AuditLog.action == "MASTER_UPDATED", AuditLog.ref.like("%NL-FORM%")))
