"""v1.9.10: several loads of one vehicle on one gate pass (also as a saved plan), the vehicle number carried and saved for
every way of sending, odd vehicle numbers confirmed at the start of a loading, clubbed invoices on a garage trip."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, DispatchSlip, Invoice, Loading, LoadPlan, Transporter, User
from app.services import case_service as cs
from app.services import dispatch_service as ds
from app.services import loading_service as ls
from app.services.errors import BusinessError
from tests.helpers import make_invoice, web_walk_out
from tests.test_v184_load_plans import _labelled, _vehicle
from tests.test_v18_labels_first import v18  # noqa: F401


def _user(db, name="cfa.raipur"):
    return db.scalar(select(User).where(User.username == name))


def _codes(db, inv_id):
    return [c.case_code for c in cs.label_first_cartons(db, inv_id)]


def _sid(r) -> int:
    return int(str(r.url).rsplit("/", 1)[1])


def test_two_loads_of_one_vehicle_make_one_gate_pass(v18, api, web, db):  # noqa: F811
    a, b, c = _labelled(db, api, 2), _labelled(db, api, 2), _labelled(db, api, 1)
    mgr, cfa = _user(db), db.get(Invoice, a).cfa_id
    l1 = ls.start(db, mgr, "cg04jc 8381", cfa)              # typed with a space: the same vehicle
    l2 = ls.start(db, mgr, "CG04JC8381", cfa)
    l3 = ls.start(db, mgr, "CG04AB1111", cfa)               # another vehicle: never offered
    for x in _codes(db, a):
        assert ls.scan(db, mgr, l1, x)["ok"]
    cb = _codes(db, b)
    assert ls.scan(db, mgr, l1, cb[0])["ok"] and ls.scan(db, mgr, l2, cb[1])["ok"]   # invoice b split over both loads
    assert ls.scan(db, mgr, l2, _codes(db, c)[0])["ok"]
    db.commit()
    assert [o.id for o in ls.same_vehicle(db, mgr, l1)] == [l2.id]

    dm = web("cfa.raipur")
    page = dm.get(f"/loadings/{l1.id}").text
    assert f'name="with" value="{l2.id}"' in page and l3.number not in page
    assert "1 carton not loaded" in dm.post(f"/loadings/{l1.id}/make").text           # alone, b is half loaded
    assert "not an open load" in dm.post(f"/loadings/{l1.id}/make", {"with": [str(l3.id)]}).text
    page = dm.post(f"/loadings/{l1.id}/make", {"with": [str(l2.id)]}).text           # together: complete
    nos = [db.get(Invoice, i).invoice_no for i in (a, b, c)]
    assert all(n in page for n in nos) and f"{l1.number} + {l2.number}" in page and "CG04JC8381" in page

    form = {"ids": [str(a), str(b), str(c)], **_vehicle(db), f"cases_{a}": "2", f"cases_{b}": "2", f"cases_{c}": "1",
            "vehicle_no": "CG04JC8381", "loading_id": str(l1.id), "with_ids": str(l2.id), "loaded_ids": f"{a},{b},{c}"}
    d = _labelled(db, api, 1)                                                          # scanned after the form opened
    assert ls.scan(db, mgr, db.get(Loading, l2.id), _codes(db, d)[0])["ok"]
    db.commit()
    assert "changed after the gate pass was opened" in dm.post("/gatepass/new", form).text
    ls.take_off(db, mgr, db.get(Loading, l2.id), d)
    db.commit()

    r = dm.post("/gatepass/new", form)
    sid = _sid(r)
    assert r.status_code == 200 and "generated" in r.text                          # the gate pass page opens
    db.expire_all()
    slip = db.get(DispatchSlip, sid)
    assert {ln.invoice_id for ln in slip.lines} == {a, b, c} and slip.verified_cases == 5
    assert slip.vehicle_no == "CG04JC8381" and slip.snapshot["vehicle_no"] == "CG04JC8381"
    for lo in (l1, l2):
        assert db.get(Loading, lo.id).status == Loading.MADE and db.get(Loading, lo.id).slip_id == sid
    assert db.get(Loading, l3.id).status == Loading.OPEN
    made = db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "LOADING_MADE",
                                                           AuditLog.record_id.in_([str(l1.id), str(l2.id)])))
    assert made == 2
    ds.void_gatepass(db, _user(db, "admin"), slip, "wrong vehicle, load again")      # void: every carton is free again
    db.commit()
    l4 = ls.start(db, mgr, "CG04JC8381", cfa)
    assert all(ls.scan(db, mgr, l4, x)["ok"] for i in (a, b, c) for x in _codes(db, i))
    db.rollback()


def test_two_loads_saved_as_one_plan_operator_makes_the_gate_pass(v18, api, web, db):  # noqa: F811
    a, b = _labelled(db, api, 1), _labelled(db, api, 1)
    mgr, cfa = _user(db), db.get(Invoice, a).cfa_id
    l1, l2 = ls.start(db, mgr, "CG04JC8382", cfa), ls.start(db, mgr, "CG04JC8382", cfa)
    assert ls.scan(db, mgr, l1, _codes(db, a)[0])["ok"] and ls.scan(db, mgr, l2, _codes(db, b)[0])["ok"]
    db.commit()
    web("cfa.raipur").post("/load-plans/save", {"ids": [a, b], f"cases_{a}": "1", f"cases_{b}": "1", **_vehicle(db),
                                                "vehicle_no": "CG04JC8382", "loading_id": str(l1.id),
                                                "with_ids": str(l2.id), "loaded_ids": f"{a},{b}"})
    plan = db.scalar(select(LoadPlan).where(LoadPlan.status == "OPEN").order_by(LoadPlan.id.desc()))
    assert plan.fields["loading_id"] == str(l1.id) and plan.fields["with_ids"] == str(l2.id)
    with pytest.raises(BusinessError, match="saved as vehicle plan"):               # the second load is locked too
        ls.remove(db, mgr, db.get(Loading, l2.id), _codes(db, b)[0])
    db.rollback()
    assert ls.same_vehicle(db, mgr, db.get(Loading, l1.id)) == []

    web("operator.raipur").post(f"/load-plans/{plan.id}/make")
    db.expire_all()
    plan = db.get(LoadPlan, plan.id)
    assert plan.status == "MADE"
    assert {db.get(Loading, x).slip_id for x in (l1.id, l2.id)} == {plan.slip_id}
    assert db.get(DispatchSlip, plan.slip_id).verified_cases == 2
    res = web_walk_out(plan.slip_id)                                                 # the guard: Pawatis + gatepass only
    assert res["ok"] and res["gone_out"]


def test_vehicle_number_kept_for_direct_pickup_and_printed(v18, api, web, db):  # noqa: F811
    inv = db.get(Invoice, _labelled(db, api, 1))
    osho = db.scalar(select(Transporter.id).where(Transporter.code == "OSHO"))
    req = ds.GatepassRequest(mode="DIRECT", transporter_id=osho, pickup_mode="REGULAR", cases={inv.id: 1},
                             vehicle_no="cg08 l 2594")
    slip = ds.create_gatepass(db, _user(db, "admin"), [inv], req)
    assert slip.vehicle_no == "CG08L2594" and slip.snapshot["vehicle_no"] == "CG08L2594"
    db.commit()
    assert "CG08L2594" in web("admin").post(f"/gatepass/{slip.id}/print", {"size": "A5", "mode": "print"}).text
    page = web("cfa.raipur").get("/gatepass/new").text                              # the box is outside the auto box
    assert page.index('id="gp-veh"') > page.index('id="gp-box-hint"')


def test_odd_vehicle_number_is_confirmed_before_the_loading_opens(v18, api, web, db):  # noqa: F811
    inv = db.get(Invoice, _labelled(db, api, 1))
    mgr = _user(db)
    with pytest.raises(ls.OddVehicle, match="letter O"):
        ls.start(db, mgr, "CGO4JC8381", inv.cfa_id)
    assert ls.start(db, mgr, "CGO4JC8381", inv.cfa_id, confirmed=True).vehicle_no == "CGO4JC8381"
    db.rollback()
    w = web("cfa.raipur")
    page = w.post("/loadings", {"vehicle_no": "CGO4JC8381", "cfa_id": str(inv.cfa_id)}).text
    assert "The number is right" in page and 'value="CGO4JC8381"' in page
    n = db.scalar(select(func.count(Loading.id)))
    w.post("/loadings", {"vehicle_no": "CGO4JC8381", "cfa_id": str(inv.cfa_id), "vehicle_ok": "1"})
    assert db.scalar(select(func.count(Loading.id))) == n + 1


def test_clubbed_invoices_on_a_garage_trip_follow_the_first_invoice(v18, api, web, db):  # noqa: F811
    """Friday 4 Dec: the second invoice of a club (0 cases, no garage of its own) must not block the gate pass."""
    adm = _user(db, "admin")
    ia, ib = (make_invoice(api("admin"), customer="C-HRM01", boxes=1)["id"] for _ in range(2))
    a, b = db.get(Invoice, ia), db.get(Invoice, ib)
    cs.club_invoices(db, adm, [a, b], 2)
    cs.record_invoice_print(db, adm, a, result="PRINTED")
    db.commit()
    from app.web.gatepass_routes import _inv_json
    assert _inv_json(db, b)["club_role"] == "member" and _inv_json(db, b)["club_lead"] == a.invoice_no
    osho = db.scalar(select(Transporter.id).where(Transporter.code == "OSHO"))
    f = {**_vehicle(db), "transporter_id": "", "ids": [str(ia), str(ib)], f"cases_{ia}": "2", f"cases_{ib}": "0",
         f"recv_{ia}": str(osho)}                                                    # only the first invoice has a garage
    sid = _sid(web("admin").post("/gatepass/new", f))
    db.expire_all()
    slip = db.get(DispatchSlip, sid)
    assert {ln.invoice_id for ln in slip.lines} == {ia, ib} and slip.total_cases == 2
    assert db.get(Invoice, ib).transporter_id == osho == db.get(Invoice, ia).transporter_id
    from app.services import pawati_service as pws
    pw = pws.active(db, slip)
    assert len(pw) == 1 and b.invoice_no in pw[0].bill_nos and pw[0].cartons == 2     # the Garage Pawati lists both
    page = web("cfa.raipur").get("/gatepass/new").text
    assert "All invoices to (optional)" in page and "own.some(" in page
