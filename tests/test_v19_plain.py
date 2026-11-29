"""v1.9 Plain labels (no Tulsyan name and logo): chosen per invoice on Labels to Print or by a Settings rule, kept
apart only in the audit log. Also: the Garage Pawati print without company line / signature boxes."""
from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog, Invoice
from app.services import case_service as cs
from app.services import settings_service as cfg
from tests.helpers import make_invoice
from tests.test_v18_labels_first import v18  # noqa: F401


def _org(db):
    return cfg.get(db, "org.name")


def test_plain_switch_prints_without_the_org_name_and_is_audited(v18, api, web, db):  # noqa: F811
    a = make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"]
    b = make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"]
    w = web("cfa.raipur")
    assert "Make ticked Plain" in w.get("/labels-desk").text
    w.post("/labels-desk/plain", {"id": str(a)})                  # switch one invoice to Plain
    db.expire_all()
    assert db.get(Invoice, a).plain_labels is True and cs.is_plain(db, db.get(Invoice, b)) is False

    sheet = w.post("/labels-desk/print-all").text                # one run, Plain and Tulsyan mixed
    na, nb = (db.get(Invoice, i).invoice_no for i in (a, b))
    tops = {inv: part.split('<div class="top">')[1].split("</div>")[0]
            for inv, part in ((na, sheet.split(f"Inv {na}")[0].rsplit('<div class="label">', 1)[1]),
                              (nb, sheet.split(f"Inv {nb}")[0].rsplit('<div class="label">', 1)[1]))}
    assert _org(db) not in tops[na] and _org(db) in tops[nb]

    ids = sheet.split('name="ids" value="')[1].split('"')[0]
    w.post("/labels-desk/all/confirm", {"ids": ids, "result": "PRINTED"})
    acts = {x.action for x in db.scalars(select(AuditLog).where(AuditLog.module == cs.PLAIN))}
    assert {"PLAIN_LABELS_ON", "PLAIN_LABELS_PRINTED"} <= acts


def test_settings_rule_makes_a_company_prefix_plain_and_staff_can_switch_back(v18, api, web, db):  # noqa: F811
    inv_id = make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"]
    inv = db.get(Invoice, inv_id)
    cfg.set_value(db, "labels.plain_rules", f"{inv.company.code}:{inv.invoice_no[:2]}")
    db.commit()
    try:
        assert cs.is_plain(db, inv) is True
        web("cfa.raipur").post("/labels-desk/plain", {"ids": [str(inv_id)], "plain": "0"})
        db.expire_all()
        assert cs.is_plain(db, db.get(Invoice, inv_id)) is False   # the choice on the screen wins over the rule
    finally:
        cfg.set_value(db, "labels.plain_rules", "")
        db.commit()


def test_plain_rules_setting_starts_empty():
    assert cfg.DEFAULTS["labels.plain_rules"][0] == ""


def test_pawati_print_has_no_company_line_or_signature_boxes():
    from pathlib import Path
    html = Path("app/templates/pawati/print.html").read_text(encoding="utf-8")
    assert "Receiver's signature" not in html and "s.company" not in html and "outline: 1px dashed" in html
