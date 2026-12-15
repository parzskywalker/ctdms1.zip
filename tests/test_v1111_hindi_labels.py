"""v1.11.1 case label style per depot (Tulsyan / Plain x English / Hindi) chosen in Settings, Hindi names by sound with
the Masters "Hindi name" box winning, audited changes."""
from __future__ import annotations

from sqlalchemy import select

from app.models import CFA, AuditLog, Invoice, User
from app.services import case_service as cs
from app.services.hindi import to_hindi
from tests.helpers import make_invoice


def test_to_hindi_words_rules_and_hindi_input():
    assert to_hindi("MAA DURGA MEDICAL AGENCY") == "माँ दुर्गा मेडिकल एजेंसी"
    assert to_hindi("Bilaspur") == "बिलासपुर"
    assert to_hindi("Nikhil Singh") == "निखिल सिंह"          # sound rules + n before a consonant
    assert to_hindi("Mahendra Kumar & Sons") == "महेंद्र कुमार एंड संस"
    assert to_hindi("बिलासपुर") == "बिलासपुर" and to_hindi("") == "" and to_hindi(None) == ""


def test_label_style_setting_rows_and_print(web, api, db):
    adm = db.scalar(select(User).where(User.username == "admin"))
    inv = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=2)["id"])
    cfa = db.get(CFA, inv.cfa_id)
    old_style = cfa.label_style
    try:
        page = web("admin").get("/settings/label-style")
        assert page.status_code == 200 and "Case label style" in page.text and f"style_{cfa.id}" in page.text
        r = web("admin").post("/settings/label-style", data={f"style_{cfa.id}": "HI"})
        assert r.status_code == 200
        db.expire_all()
        assert db.get(CFA, cfa.id).label_style == "HI"
        assert db.scalar(select(AuditLog).where(AuditLog.action == "LABEL_STYLE_CHANGED",
                                                AuditLog.record_id == str(cfa.id)).order_by(AuditLog.id.desc()))
        assert web("admin").post("/settings/label-style", data={f"style_{cfa.id}": "Z"}).status_code in (400, 200)
        db.expire_all()
        assert db.get(CFA, cfa.id).label_style == "HI"                     # unknown style refused

        inv = db.get(Invoice, inv.id)
        cartons = cs.label_invoice(db, adm, inv, 2)
        db.commit()
        cfa = db.get(CFA, cfa.id)
        cfa.label_style = "HI"                                               # Tulsyan + Hindi
        db.commit()
        row = cs.label_rows(db, None, cartons)[0]
        assert row["hindi"] and not row["plain"] and row["cust_name"] == to_hindi(inv.customer.name)
        assert row["area_name"] == (to_hindi(inv.location.name) if inv.location else "")
        inv.customer.name_hi = "सुधारा हुआ नाम"                           # the Masters box wins
        db.commit()
        assert cs.label_rows(db, None, cartons)[0]["cust_name"] == "सुधारा हुआ नाम"
        html = web("admin").get(f"/labels-desk/{inv.id}/print").text
        assert "सुधारा हुआ नाम" in html and "बिल नं." in html and 'class="label hi"' in html
        from app.services import settings_service as cfg
        org = cfg.get(db, "org.name")
        if org:
            from markupsafe import escape
            assert f"<span>{escape(org)}</span>" in html                              # firm name stays in English

        cfa.label_style = "PHI"                                              # Plain + Hindi: no firm name
        db.commit()
        row = cs.label_rows(db, None, cartons)[0]
        assert row["plain"] and row["hindi"]

        cfa.label_style = "PEN"                                              # Plain + English
        db.commit()
        row = cs.label_rows(db, None, cartons)[0]
        assert row["plain"] and not row["hindi"] and row["cust_name"] == inv.customer.name

        cfa.label_style = "EN"                                               # Tulsyan + English, as before
        db.commit()
        row = cs.label_rows(db, None, cartons)[0]
        assert not row["hindi"] and row["cust_name"] == inv.customer.name
        html = web("admin").get(f"/labels-desk/{inv.id}/print").text
        assert "बिल नं." not in html and "सुधारा हुआ नाम" not in html
    finally:
        db.rollback()
        cfa = db.get(CFA, cfa.id)
        cfa.label_style = old_style or "EN"
        inv = db.get(Invoice, inv.id)
        inv.customer.name_hi = None
        db.commit()


def test_english_hindi_switch_per_invoice_on_labels_desk(web, api, db):
    """v1.11.1: English | Hindi switch per invoice on Labels to Print; the depot style is only the starting choice."""
    inv = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"])
    other = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"])
    cfa = db.get(CFA, inv.cfa_id)
    old_style = cfa.label_style
    try:
        cfa.label_style = "EN"
        db.commit()
        page = web("admin").get("/labels-desk").text
        assert "Make ticked Hindi" in page and 'form="lang-form"' in page and "data-lang-toggle" in page
        assert not cs.is_hindi(db, inv)
        web("admin").post("/labels-desk/lang", data={"id": str(inv.id)})          # switch one row
        db.expire_all()
        assert db.get(Invoice, inv.id).label_hindi is True and not cs.is_hindi(db, db.get(Invoice, other.id))
        assert db.scalar(select(AuditLog).where(AuditLog.action == "LABEL_LANGUAGE_CHANGED",
                                                AuditLog.record_id == str(inv.id)))
        adm = db.scalar(select(User).where(User.username == "admin"))
        cartons = cs.label_invoice(db, adm, db.get(Invoice, inv.id), 1)
        db.commit()
        row = cs.label_rows(db, None, cartons)[0]
        assert row["hindi"] and not row["plain"]                                  # Tulsyan + Hindi for this one only
        web("admin").post("/labels-desk/lang", data={"ids": [str(inv.id), str(other.id)], "hindi": "0"})
        db.expire_all()
        assert not cs.is_hindi(db, db.get(Invoice, inv.id)) and not cs.is_hindi(db, db.get(Invoice, other.id))
        cfa = db.get(CFA, cfa.id)
        cfa.label_style = "HI"                                                    # chosen English wins over the depot
        db.commit()
        assert not cs.is_hindi(db, db.get(Invoice, inv.id))
        assert web("admin").post("/labels-desk/lang", data={}).status_code in (200, 303)   # nothing ticked: refused
    finally:
        db.rollback()
        cfa = db.get(CFA, cfa.id)
        cfa.label_style = old_style or "EN"
        db.commit()


def test_label_style_needs_depot_manager_or_admin(web, db):
    plain = db.scalar(select(User).where(User.is_active.is_(True), User.username != "admin"))
    if plain is None or plain.can("admin.settings") or plain.can("load.plan"):
        return
    assert web(plain.username).get("/settings/label-style").status_code in (302, 303, 403)


def test_flag_word_lrs_lists_then_flags_without_clearing(api, db, capsys):
    from app.cli import main
    from app.models import Transporter
    trs = Transporter(code="T-WORDLR", name="Word LR Test Carrier", no_lr=False)
    db.add(trs)
    db.commit()
    a = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"])
    b = db.get(Invoice, make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"])
    a.transporter_id, a.lr_no = trs.id, "RAMKUMAR"
    b.transporter_id, b.lr_no = trs.id, "LR 4521"                        # a real number: not flagged
    db.commit()
    main(["flag-word-lrs", "--transporter", "word lr test carrier"])     # list only
    assert "1 word-LR(s)" in capsys.readouterr().out
    db.expire_all()
    assert not db.get(Transporter, trs.id).no_lr
    main(["flag-word-lrs", "--transporter", "Word LR Test Carrier", "--apply"])
    db.expire_all()
    assert db.get(Transporter, trs.id).no_lr and db.get(Invoice, a.id).lr_no == "RAMKUMAR"   # kept, not cleared
    flags = db.scalars(select(AuditLog).where(AuditLog.action == "LR_FLAGGED", AuditLog.record_id == str(a.id))).all()
    assert len(flags) == 1 and "RAMKUMAR" in flags[0].reason
    assert not db.scalar(select(AuditLog).where(AuditLog.action == "LR_FLAGGED", AuditLog.record_id == str(b.id)))
