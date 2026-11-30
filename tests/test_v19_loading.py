"""v1.9 step 2: scan the cartons into a vehicle while loading; the loaded invoices become one gatepass."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import CaseStatus, DispatchException, DispatchSlip, Invoice, Loading, Transporter, User
from app.services import case_service as cs
from app.services import dispatch_service as ds
from app.services import gate_service
from app.services.utils import to_local
from app.services import loading_service as ls
from app.services import pawati_service as pws
from app.services import settings_service as cfg
from app.services.errors import BusinessError
from tests.helpers import local_auto, make_invoice
from tests.test_v18_labels_first import v18  # noqa: F401


def _adm(db):
    return db.scalar(select(User).where(User.username == "admin"))


def _mk(api, *boxes, customer="C-HRM01"):
    """Invoices first (own session): the test session must not hold a write lock while the API writes."""
    return [make_invoice(api("admin"), customer=customer, boxes=n)["id"] for n in boxes]


def _labelled(db, inv_id, boxes, *, printed=True):
    adm = _adm(db)
    inv = db.get(Invoice, inv_id)
    cs.label_invoice(db, adm, inv, boxes)
    if printed:
        cs.record_invoice_print(db, adm, inv, result="PRINTED")
    db.flush()
    return inv, [c.case_code for c in cs.label_first_cartons(db, inv.id)]


def _req(db, inv_id, n=None, **kw):
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    return ds.GatepassRequest(**local_auto(db), transporter_id=osho.id, cases={inv_id: n}, **kw)


def test_scan_adds_invoice_and_refuses_bad_codes(v18, api, db):  # noqa: F811
    adm = _adm(db)
    ia, ip = _mk(api, 2, 1)
    a, codes_a = _labelled(db, ia, 2)
    p, codes_p = _labelled(db, ip, 1, printed=False)
    l1, l2 = ls.start(db, adm, "mh40ab1234", a.cfa_id), ls.start(db, adm, "MH40 CD 9999", a.cfa_id)
    assert l1.number == f"L-{l1.id:04d}" and l1.vehicle_no == "MH40AB1234"

    r = ls.scan(db, adm, l1, codes_a[0])
    assert r["ok"] and "1/2" in r["message"]
    case = cs.find_case(db, codes_a[0])
    assert case.loading_id == l1.id and case.status == CaseStatus.SCANNED and case.loaded_at
    assert ls.summary(db, l1)[0]["scanned"] == 1 and not ls.summary(db, l1)[0]["complete"]

    assert "Already scanned" in ls.scan(db, adm, l1, codes_a[0])["message"]                    # duplicate
    other = ls.scan(db, adm, l2, codes_a[0])                                                   # on another loading
    assert not other["ok"] and l1.number in other["message"] and l1.vehicle_no in other["message"]
    assert "label not printed" in ls.scan(db, adm, l1, codes_p[0])["message"]                  # not printed
    assert not ls.scan(db, adm, l1, "1234567890")["ok"] and not ls.scan(db, adm, l1, "abc")["ok"]
    ls.scan(db, adm, l1, codes_a[1])
    assert ls.summary(db, l1)[0]["complete"]
    ls.cancel(db, adm, l2)
    with pytest.raises(BusinessError, match="cancelled"):
        ls.scan(db, adm, l2, codes_a[0])
    db.rollback()


def test_remove_take_off_waiting_and_banner(v18, api, db):  # noqa: F811
    adm = _adm(db)
    ia, ib = _mk(api, 3, 2)
    a, ca = _labelled(db, ia, 3)
    b, cb = _labelled(db, ib, 2)          # same customer: same area
    lo = ls.start(db, adm, "MH12ZZ0001", a.cfa_id)
    for c in ca:
        ls.scan(db, adm, lo, c)
    r = ls.remove(db, adm, lo, ca[2])
    assert r["ok"] and cs.find_case(db, ca[2]).loading_id is None and cs.find_case(db, ca[2]).status == CaseStatus.LABELLED
    assert cs.find_case(db, ca[2]).left_loading_id == lo.id
    assert not ls.remove(db, adm, lo, cb[0])["ok"]                                              # not on this loading

    assert ls.take_off(db, adm, lo, a.id) == 2                                                   # the rest of invoice a
    wait = ls.waiting(db, adm)
    area = a.location.name
    assert wait[area]["cartons"] >= 3 and a.id in wait[area]["invoices"]
    assert wait[area]["left"] == to_local(max(cs.find_case(db, c).loaded_at for c in ca))                  # v1.9.4: the depot's date, not UTC
    ls.scan(db, adm, lo, cb[0])                                                                  # invoice b in the same area
    banner = " ".join(ls.banners(db, adm, lo))
    assert f"Also waiting for {area}" in banner and "Scan them to load" in banner and f"L-{lo.id:04d}" in banner

    ls.scan(db, adm, lo, ca[0])                                                                  # scanned again: leaves the list
    assert ca[0] and cs.find_case(db, ca[0]).left_loading_id == lo.id and cs.find_case(db, ca[0]).loading_id == lo.id
    assert wait[area]["invoices"][a.id]["cartons"] == 3
    assert ls.waiting(db, adm)[area]["invoices"][a.id]["cartons"] == 2

    n = ls.cancel(db, adm, lo)                                                                   # all cartons come back
    assert n == 2 and cs.find_case(db, cb[0]).loading_id is None and lo.status == Loading.CANCELLED
    db.rollback()


def test_partial_blocks_short_needs_reason_and_gate_pass_keeps_cartons_scanned(v18, api, db):  # noqa: F811
    adm = _adm(db)
    i1, i2 = _mk(api, 2, 3)
    full, cf = _labelled(db, i1, 2)
    part, cp = _labelled(db, i2, 3)
    lo = ls.start(db, adm, "MH12ZZ0002", full.cfa_id)
    for c in cf + cp[:2]:
        ls.scan(db, adm, lo, c)
    with pytest.raises(BusinessError, match=rf"{part.invoice_no}: 1 carton not loaded"):
        ls.prepare_gatepass(db, adm, lo)
    with pytest.raises(BusinessError, match="at least 5"):
        ls.let_go_short(db, adm, lo, part.id, "no")
    clerk = db.scalar(select(User).where(User.username == "cfa.raipur"))
    if clerk is not None and not clerk.can("exception.approve"):
        with pytest.raises(BusinessError, match="Depot Manager"):
            ls.let_go_short(db, clerk, lo, part.id, "box damaged in the godown")
    ls.let_go_short(db, adm, lo, part.id, "one carton damaged in the godown")
    assert db.scalar(select(DispatchException.kind).where(DispatchException.invoice_id == part.id)) == "LOAD_SHORT"

    plan = ls.prepare_gatepass(db, adm, lo)                                                      # now allowed
    assert plan["cases"] == {full.id: 2, part.id: 2} and db.get(Invoice, part.id).boxes == 2
    ls.precheck(db, adm, lo.id)
    invs = [db.get(Invoice, full.id), db.get(Invoice, part.id)]
    req = ds.GatepassRequest(**local_auto(db), transporter_id=db.scalar(select(Transporter.id).where(Transporter.code == "OSHO")),
                             cases={full.id: 2, part.id: 2})
    slip = ds.create_gatepass(db, adm, invs, req, loading=lo)
    ls.link_slip(db, adm, lo, slip)
    assert lo.status == Loading.MADE and lo.slip_id == slip.id

    cases = cs.cases_of(db, slip)
    assert len(cases) == 4 and all(c.status == CaseStatus.SCANNED for c in cases)               # not asked again
    assert cs.progress(db, slip)["complete"] and cs.gate_clear(db, slip) == []
    left = cs.find_case(db, cp[2])
    assert left.slip_id is None and left.loading_id is None and left.left_loading_id == lo.id   # waits to load

    gate_service.prepare(db, adm, slip)                                                          # labels, gatepass, Pawatis printed
    pw = pws.active(db, slip)
    cfg.set_value(db, "gate.pawati_scan_required", True)
    if pw:                                                                                       # Pawati scan is compulsory
        with pytest.raises(BusinessError, match="Pawati not scanned"):
            ds.gate_scan_out(db, adm, slip)
        for p in pw:
            assert pws.gate_scan(db, adm, slip, f"PW{p.id}")
        db.flush()
    with pytest.raises(BusinessError, match="photograph the gatepass"):                          # the short exception is on it
        ds.gate_scan_out(db, adm, slip)
    slip.signature_photo = "signatures/test.jpg"
    assert ds.gate_scan_out(db, adm, slip) == 2                                                  # only gatepass + Pawatis scanned
    assert all(c.status == CaseStatus.DISPATCHED for c in cs.cases_of(db, slip))
    db.rollback()


def test_pawati_scan_setting_default_on_and_can_be_switched_off(v18, api, db):  # noqa: F811
    assert cfg.DEFAULTS["gate.pawati_scan_required"][0] == "true"
    adm = _adm(db)
    inv, _ = _labelled(db, _mk(api, 1)[0], 1)
    slip = ds.create_gatepass(db, adm, [inv], _req(db, inv.id))
    gate_service.prepare(db, adm, slip)
    cfg.set_value(db, "gate.pawati_scan_required", False)
    assert pws.gate_clear(db, slip) == []
    cfg.set_value(db, "gate.pawati_scan_required", True)
    if pws.active(db, slip):
        assert "not scanned" in pws.gate_clear(db, slip)[0]
        gate_service.scan_cases(db, adm, slip)          # cases + Pawatis scanned
        assert pws.gate_clear(db, slip) == []
    db.rollback()


def test_garage_default_is_the_one_last_used_for_that_location(v18, api, db):  # noqa: F811
    adm = _adm(db)
    i1, i2 = _mk(api, 1, 1)
    first, _ = _labelled(db, i1, 1)
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    slip = ds.create_gatepass(db, adm, [first], _req(db, first.id))
    second, _ = _labelled(db, i2, 1)
    assert slip.transporter_id == osho.id
    assert ls.last_garage(db, second) == osho.id
    from app.web.gatepass_routes import _inv_json
    assert _inv_json(db, second)["last_tr"] == osho.id
    db.rollback()


def test_loading_screens_scan_make_gatepass_and_gate_out_by_pawati_and_gatepass_only(v18, api, web, db):  # noqa: F811
    from tests.helpers import web_walk_out
    inv, codes = _labelled(db, _mk(api, 2)[0], 2)
    db.commit()
    osho = db.scalar(select(Transporter.id).where(Transporter.code == "OSHO"))
    la = local_auto()
    w = web("admin")
    assert "Loading" in w.get("/loadings").text
    w.post("/loadings", {"vehicle_no": "mh40ab7777", "cfa_id": str(inv.cfa_id)})
    lid = db.scalar(select(Loading.id).order_by(Loading.id.desc()))
    assert "MH40AB7777" in w.get(f"/loadings/{lid}").text
    r = w.post(f"/loadings/{lid}/scan", {"code": codes[0], "mode": "scan"}).json()
    assert r["ok"] and r["rows"][0]["scanned"] == 1 and r["rows"][0]["total"] == 2
    assert "not loaded" in w.post(f"/loadings/{lid}/make").text                                  # partial: refused (flash)
    w.post(f"/loadings/{lid}/scan", {"code": codes[1], "mode": "scan"})
    page = w.post(f"/loadings/{lid}/make").text                                                  # complete: builder opens
    assert inv.invoice_no in page and 'name="loading_id"' in page and "MH40AB7777" in page

    form = {"ids": [str(inv.id)], "mode": "TRANSPORTER", "transporter_id": str(osho), "pickup_mode": "OUTSIDE_AUTO",
            "outside_auto_id": str(la["outside_auto_id"]), "auto_method": "PER_TRIP", "trip_charge": "300",
            f"cases_{inv.id}": "2", "vehicle_no": "MH40AB7777"}
    assert "being loaded" in w.post("/gatepass/new", form).text                                  # the old way is refused
    r = w.post("/gatepass/new", {**form, "loading_id": str(lid)})
    sid = int(str(r.url).rsplit("/", 1)[1])
    db.expire_all()
    assert db.get(Loading, lid).status == Loading.MADE and db.get(Loading, lid).slip_id == sid
    assert [c.status for c in cs.cases_of(db, db.get(DispatchSlip, sid))] == [CaseStatus.SCANNED] * 2
    assert db.get(DispatchSlip, sid).verified_cases == 2
    res = web_walk_out(sid)                              # labels + gatepass + Pawatis printed; guard scans Pawatis + gatepass
    assert res["ok"] and res["gone_out"]
    db.expire_all()
    assert all(c.status == CaseStatus.DISPATCHED for c in cs.cases_of(db, db.get(DispatchSlip, sid)))


def test_short_leftover_cartons_are_not_offered_again(v18, api, db):  # noqa: F811
    """A short invoice went on its gatepass with a recorded exception: its leftover cartons are not listed as waiting
    (they could not join another vehicle) and a new loading refuses them."""
    adm = _adm(db)
    i1 = _mk(api, 2)[0]
    inv, codes = _labelled(db, i1, 2)
    lo = ls.start(db, adm, "MH12ZZ0003", inv.cfa_id)
    ls.scan(db, adm, lo, codes[0])
    ls.let_go_short(db, adm, lo, inv.id, "second carton damaged")
    ls.prepare_gatepass(db, adm, lo)
    slip = ds.create_gatepass(db, adm, [db.get(Invoice, inv.id)], _req(db, inv.id, 1), loading=lo)
    ls.link_slip(db, adm, lo, slip)
    assert inv.id not in ls.waiting(db, adm).get(inv.location.name, {}).get("invoices", {})
    lo2 = ls.start(db, adm, "MH12ZZ0004", inv.cfa_id)
    res = ls.scan(db, adm, lo2, codes[1])
    assert not res["ok"] and "already on a gate pass" in res["message"]
    db.rollback()


def test_clubbed_invoices_load_together_and_make_one_gate_pass(v18, api, db):  # noqa: F811
    """Steps 2 + 3: a club's cartons carry the lead invoice; scanning them loads the whole club."""
    adm = _adm(db)
    ia, ib = _mk(api, 1, 1)
    a, b = db.get(Invoice, ia), db.get(Invoice, ib)
    g = cs.club_invoices(db, adm, [a, b], 2)
    cs.record_invoice_print(db, adm, a, result="PRINTED")
    codes = [c.case_code for c in cs.label_first_cartons(db, a.id)]
    lo = ls.start(db, adm, "MH12ZZ0009", a.cfa_id)
    for c in codes:
        assert ls.scan(db, adm, lo, c)["ok"]
    prep = ls.prepare_gatepass(db, adm, lo)
    assert ia in prep["ids"]
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    req = ds.GatepassRequest(**local_auto(db), transporter_id=osho.id, cases={ia: 2, ib: 0})
    slip = ds.create_gatepass(db, adm, [db.get(Invoice, ia), db.get(Invoice, ib)], req, loading=lo)
    ls.link_slip(db, adm, lo, slip)
    assert {ln.invoice_id for ln in slip.lines} == {ia, ib} and g.id
    assert sum(ln.cases for ln in slip.lines) == 2                         # cartons counted once
    assert all(c.status == CaseStatus.SCANNED for c in cs.cases_of(db, slip))
    db.rollback()


def test_loading_screen_has_the_phone_camera_scanner(v18, api, web, db):  # noqa: F811
    adm = _adm(db)
    inv = db.get(Invoice, _mk(api, 1)[0])
    lo = ls.start(db, adm, "MH12ZZ0010", inv.cfa_id)
    db.commit()
    page = web("cfa.raipur").get(f"/loadings/{lo.id}").text
    assert 'id="cam"' in page and "BarcodeDetector" in page and "Phone camera (F7)" in page
