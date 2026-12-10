"""v1.10.7: Make Gatepass (/gatepass/new) lists the open loads of the vehicle typed in its Vehicle no box."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.models import Loading, User


def _u(db, name):
    return db.scalar(select(User).where(User.username == name))


@pytest.fixture()
def loads(db):
    raipur, bilaspur = _u(db, "cfa.raipur"), _u(db, "operator.bilaspur")
    made = []

    def add(user, vehicle, status="OPEN"):
        lo = Loading(cfa_id=user.cfas[0].id, vehicle_no=vehicle, status=status, created_by_id=user.id)
        db.add(lo)
        db.commit()
        made.append(lo.id)
        return lo

    yield add
    db.rollback()
    if made:
        db.execute(delete(Loading).where(Loading.id.in_(made)))
        db.commit()


def _ids(w, vehicle):
    r = w.get("/gatepass/open-loads", params={"vehicle": vehicle})
    assert r.status_code == 200
    return [x["id"] for x in r.json()["loads"]], r.json()


def test_open_loads_of_a_vehicle(web, db, loads):
    cfa = _u(db, "cfa.raipur")
    a, b = loads(cfa, "CG04JC8381"), loads(cfa, "CG 04 jc 8381")
    loads(cfa, "CG04JC8381", "MADE")
    loads(cfa, "CG04JC8381", "CANCELLED")
    loads(cfa, "CG04JC0000")
    w = web("operator.raipur")
    for typed in ("CG04JC8381", "cg04 jc 8381", " Cg-04-Jc-8381 "):
        ids, data = _ids(w, typed)
        assert ids == [a.id, b.id]
    row = data["loads"][0]
    assert row["number"] == a.number and row["cartons"] == 0 and row["started_by"] and row["started"]
    assert data["can_make"] is False                                  # an operator cannot plan loads: no button
    assert _ids(web("cfa.raipur"), "CG04JC8381")[1]["can_make"] is True
    assert _ids(w, "")[0] == [] and _ids(w, "XX99ZZ0001")[0] == []


def test_other_depot_loads_are_not_shown(web, db, loads):
    loads(_u(db, "operator.bilaspur"), "CG10AB1234")
    assert _ids(web("operator.raipur"), "CG10AB1234")[0] == []
    assert len(_ids(web("operator.bilaspur"), "CG10AB1234")[0]) == 1


def test_refused_without_permission(web):
    r = web("gate.raipur").get("/gatepass/open-loads", params={"vehicle": "CG04JC8381"})
    assert r.status_code in (302, 303, 403)
    assert "loads" not in r.text


def test_make_gatepass_page_has_the_notice_box(web):
    html = web("cfa.raipur").get("/gatepass/new").text
    assert 'id="gp-loads"' in html and "/gatepass/open-loads" in html and "Make from these loads" in html
