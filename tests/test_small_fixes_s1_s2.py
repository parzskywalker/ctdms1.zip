"""S1: one LR number = one customer, also inside one selection. S2: the urgent-trip reason is not a vehicle number."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Invoice, InvoiceStatus as S, Transporter, User
from app.services import dispatch_service as ds
from app.services.errors import BusinessError
from app.services.utils import local_today
from tests.helpers import local_auto, make_invoice


def _adm(db):
    return db.scalar(select(User).where(User.username == "admin"))


def _on_gatepass(db, api, customer):
    inv = db.get(Invoice, make_invoice(api("admin"), customer=customer, boxes=3)["id"])
    inv.status, inv.dispatch_date, inv.lr_no = S.SLIP_GENERATED, local_today(), None
    inv.transporter_id = db.scalar(select(Transporter.id).where(Transporter.code == "OSHO"))
    db.commit()
    return inv


def test_s1_one_lr_for_invoices_of_several_customers_is_refused(db, api):
    a, b = _on_gatepass(db, api, "C-VDP01"), _on_gatepass(db, api, "C-ABC01")
    with pytest.raises(BusinessError, match=r"These invoices are for 2 customers - enter one LR per customer\."):
        ds.set_lr(db, _adm(db), [a, b], "LOCAL")
    db.rollback()
    assert db.get(Invoice, a.id).lr_no is None and db.get(Invoice, b.id).lr_no is None


def test_s1_two_invoices_of_one_customer_take_one_lr_and_it_can_be_cleared_for_any_selection(db, api):
    a, b = _on_gatepass(db, api, "C-VDP01"), _on_gatepass(db, api, "C-VDP01")
    assert ds.set_lr(db, _adm(db), [a, b], "S1LR-7001") == 2
    assert db.get(Invoice, a.id).lr_no == db.get(Invoice, b.id).lr_no == "S1LR-7001"
    c = _on_gatepass(db, api, "C-ABC01")
    ds.set_lr(db, _adm(db), [c], "S1LR-7002")
    # clearing works for a selection of several customers
    ds.set_lr(db, _adm(db), [a, b, c], None, reason="cleared by mistake")
    db.rollback()


def _urgent_problems(db, api, reason):
    inv = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=2)["id"])
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    req = ds.GatepassRequest(**local_auto(db), transporter_id=osho.id, cases={inv.id: None}, urgent_reason=reason)
    return ds.plan_gatepass(db, _adm(db), [inv], req)[2]


@pytest.mark.parametrize("reason", ["CG04MN9750", "CG 04 MN 9750", "cg-04-mn-9750", " cg.04.mn.9750 ", "MH12AB1234"])
def test_s2_a_bare_vehicle_number_is_not_a_reason(db, api, reason):
    problems = _urgent_problems(db, api, reason)
    assert any("This is a vehicle number - put it in Vehicle no" in p for p in problems), problems
    db.rollback()


@pytest.mark.parametrize("reason", ["Customer stock out, CG04MN9750 going anyway", "Hospital emergency order"])
def test_s2_a_real_reason_is_accepted(db, api, reason):
    problems = _urgent_problems(db, api, reason)
    assert not any("vehicle number" in p or "urgent" in p.lower() and "reason" in p.lower() for p in problems), problems
    db.rollback()
