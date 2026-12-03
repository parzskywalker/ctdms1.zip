"""v1.9.8: the dashboard splits gate pass freight into paid in cash at dispatch and TBB still to pay."""
from __future__ import annotations

from sqlalchemy import select

from app.models import Invoice, Transporter, User
from app.services import dispatch_service as ds
from app.services.dashboard import freight_payments
from app.services.reports import Filters
from app.services.utils import local_today
from tests.helpers import local_auto, new_invoice_no


def test_dashboard_shows_cash_paid_and_tbb_left_to_pay(api, web, db):
    adm = db.scalar(select(User).where(User.username == "admin"))
    f = Filters()
    before = freight_payments(db, adm, f)
    r = api("admin").post("/api/v1/invoices/ingest", json={"invoices": [{
        "invoice_no": new_invoice_no("PAY"), "invoice_date": local_today().isoformat(), "company_code": "COA",
        "cfa_code": "RPR", "customer_code": "C-HRM01", "sales_value": "42000", "boxes": 4}]})
    inv = db.get(Invoice, r.json()["rows"][0]["invoice_id"])
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    assert osho.payment_mode == "TBB"
    slip = ds.create_gatepass(db, adm, [inv], ds.GatepassRequest(**local_auto(db), transporter_id=osho.id, cases={inv.id: 4}))
    db.commit()
    assert slip.total_charge > slip.amount_paid > 0          # the local auto is paid in cash, OSHO's freight is TBB
    after = freight_payments(db, adm, f)
    assert after["cash_paid"] - before["cash_paid"] == slip.amount_paid and after["cash_slips"] == before["cash_slips"] + 1
    assert after["tbb_due"] - before["tbb_due"] == slip.total_charge - slip.amount_paid
    assert any(p["label"] == osho.name for p in after["tbb_by_party"])
    page = web("admin").get("/").text
    assert "Paid in cash" in page and "TBB - left to pay" in page and "TBB left to pay · by transporter" in page
    ds.void_gatepass(db, adm, slip, "test over, void it")                # void gate passes drop out
    db.commit()
    assert freight_payments(db, adm, f)["tbb_due"] == before["tbb_due"]


def test_dashboard_groups_filters_open_and_biggest_freight_first(web, db):
    """v1.9.9: tiles in 5 numbered groups; filters open by default (phones fold them by script); charts biggest first."""
    from app.services.dashboard import dashboard_data
    page = web("admin").get("/").text
    for name in ("Dispatch status", "Business volume", "Freight cost", "Paying transporters", "Bill check"):
        assert f"<h2>{name}</h2>" in page
    assert 'id="dash-filters" open' in page
    adm = db.scalar(select(User).where(User.username == "admin"))
    for key in ("customers", "locations", "company"):
        vals = [r["freight"] for r in dashboard_data(db, adm, Filters())[key]]
        filled = [v for v in vals if v]
        assert filled == sorted(filled, reverse=True) and vals[:len(filled)] == filled, key   # empty ones last
    ops = web("cfa.raipur").get("/").text
    assert "<h2>Waiting to dispatch</h2>" in ops and "<h2>After dispatch</h2>" in ops and "₹" not in ops
