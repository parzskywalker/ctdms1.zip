"""S3: Garage Pawati print page - 2/4/6/8 per A4 choice (default 8). S8: company filter on the LR pending screen."""
import re
import uuid

from sqlalchemy import select

from app.models import (CFA, Company, Customer, DispatchSlip, GaragePawati, Invoice, InvoiceStatus as S, Transporter,
                        User)
from app.services.utils import local_today
from tests.conftest import WebClient
from tests.helpers import make_invoice
from tests.test_rbac import _token_client


def _pawatis(db, n=3):
    cfa = db.scalar(select(CFA).where(CFA.code == "RPR"))
    co = db.scalar(select(Company).where(Company.code == "COA"))
    cust = db.scalar(select(Customer).where(Customer.code == "C-VDP01"))
    tr = db.scalar(select(Transporter))
    tag = uuid.uuid4().hex[:6].upper()
    slip = DispatchSlip(dispatch_no=f"DS/S3/{tag}", cfa_id=cfa.id, dispatch_date=local_today())
    db.add(slip)
    db.flush()
    out = []
    base = 9000 + (db.scalar(select(GaragePawati.id).order_by(GaragePawati.id.desc())) or 0)
    for i in range(n):
        p = GaragePawati(cfa_id=cfa.id, pawati_no=base + i, slip_id=slip.id, receiving_transporter_id=tr.id,
                         customer_id=cust.id, company_id=co.id, cartons=3, bill_nos="B1, B2", freight=150, amount=0,
                         snapshot={"firm": f"SLIPFIRM{i}", "depot": "Raipur", "date": "01-01-2027", "garage": "G" * 90,
                                   "to": "T" * 90, "gatepass": slip.dispatch_no})
        db.add(p)
        out.append(p)
    db.commit()
    return [p.id for p in out]


def test_pawati_print_has_per_sheet_choice_default_8_and_every_slip(db):
    ids = _pawatis(db, 3)
    html = WebClient("admin").post("/pawati/print", data={"ids": [str(i) for i in ids]}).text
    assert 'id="perSheet"' in html and "ctdms.pawatiPerSheet" in html
    assert 'data-n="8"' in html and re.search(r'<option selected>8</option>', html)
    for v in ("2", "4", "6"):
        assert f"<option>{v}</option>" in html
    assert html.count('class="slip"') == 3
    for i in range(3):
        assert f"SLIPFIRM{i}" in html


def _dispatched(db, api, company):
    inv = make_invoice(api, company=company, customer="C-VDP01", boxes=3)
    tr = db.scalar(select(Transporter).where(Transporter.no_lr.isnot(True), Transporter.is_active.is_(True)))
    row = db.get(Invoice, inv["id"])
    row.status, row.transporter_id, row.dispatch_date, row.lr_no = S.DISPATCHED, tr.id, local_today(), None
    db.commit()
    return row, tr


def test_lr_pending_company_filter_and_redirect(db):
    api = _token_client("admin")
    coa = db.scalar(select(Company).where(Company.code == "COA"))
    other = db.scalar(select(Company).where(Company.code != "COA", Company.is_active.is_(True)))
    a, tr = _dispatched(db, api, "COA")
    b, _ = _dispatched(db, api, other.code)
    b.transporter_id = tr.id
    db.commit()
    w = WebClient("admin")
    page = w.get("/gatepass/lr-pending").text
    assert 'name="company_id"' in page and "All companies" in page and a.invoice_no in page and b.invoice_no in page
    p = w.get(f"/gatepass/lr-pending?company_id={coa.id}").text
    assert a.invoice_no in p and b.invoice_no not in p
    p = w.get(f"/gatepass/lr-pending?company_id={other.id}&transporter_id={tr.id}").text
    assert b.invoice_no in p and a.invoice_no not in p
    other_tr = db.scalar(select(Transporter).where(Transporter.id != tr.id))
    assert b.invoice_no not in w.get(f"/gatepass/lr-pending?company_id={other.id}&transporter_id={other_tr.id}").text
    r = w.post("/gatepass/lr-pending", data={"transporter_id": str(tr.id), "company_id": str(coa.id)}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/gatepass/lr-pending?transporter_id={tr.id}&company_id={coa.id}"


def test_lr_pending_company_filter_never_widens_a_scoped_user(db):
    api = _token_client("admin")
    coa = db.scalar(select(Company).where(Company.code == "COA"))
    other = db.scalar(select(Company).where(Company.code != "COA", Company.is_active.is_(True)))
    a, _ = _dispatched(db, api, "COA")
    b, _ = _dispatched(db, api, other.code)
    admin = db.scalar(select(User).where(User.username == "admin"))
    admin.all_companies, admin.companies = False, [coa]
    db.commit()
    try:
        w = WebClient("admin")
        for q in ("", f"?company_id={other.id}", f"?company_id={coa.id}"):
            page = w.get("/gatepass/lr-pending" + q).text
            assert a.invoice_no in page and b.invoice_no not in page, q
        assert other.name not in re.search(r'name="company_id".*?</select>', page, re.S).group(0)
    finally:
        admin.all_companies, admin.companies = True, []
        db.commit()
