"""v1.9 step 3: invoices of one customer clubbed into shared cartons; a late invoice added to a gatepass before it leaves."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.models import AuditLog, CaseStatus, DispatchCase, GaragePawati, Invoice, PawatiStatus, Transporter, User, utcnow
from app.services import case_service as cs
from app.services import dispatch_service as ds
from app.services import late_service as late
from app.services.errors import BusinessError
from tests.helpers import local_auto, make_invoice, walk_out
from tests.test_v18_labels_first import v18  # noqa: F401


def _adm(db):
    return db.scalar(select(User).where(User.username == "admin"))


def _inv(db, api, customer="C-HRM01", boxes=2):
    db.commit()  # the API writes through its own connection: do not hold a SQLite lock
    return db.get(Invoice, make_invoice(api("admin"), customer=customer, boxes=boxes)["id"])


def _req(db, ids):
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    return ds.GatepassRequest(**local_auto(db), transporter_id=osho.id, cases={i: None for i in ids})


def _actions(db):
    db.flush()
    db.expire_all()
    return {a for (a,) in db.execute(select(AuditLog.action))}


def _club(db, api, n=3, count=4):
    adm = _adm(db)
    invs = [_inv(db, api) for _ in range(n)]
    g = cs.club_invoices(db, adm, invs, count)
    return adm, invs, g


def test_club_three_invoices_makes_shared_cartons_and_every_label_shows_all_numbers(v18, api, web, db):  # noqa: F811
    adm, invs, g = _club(db, api)
    cartons = cs.label_first_cartons(db, invs[0].id)
    assert len(cartons) == 4 and all(c.group_id == g.id and c.invoice_id == g.lead_invoice_id for c in cartons)
    assert all(not cs.label_first_cartons(db, i.id) for i in invs[1:])            # one DispatchCase set, under the first invoice
    rows = cs.label_rows(db, None, cartons)
    assert all(all(i.invoice_no in r["inv_text"] for i in invs) for r in rows)
    db.commit()
    sheet = web("admin").get(f"/labels-desk/{g.lead_invoice_id}/print").text
    assert all(i.invoice_no in sheet for i in invs) and "4 / 4" in sheet
    page = web("admin").get("/labels-desk").text                                   # the club is ONE row
    assert f'Tick {invs[0].invoice_no}' in page and not any(f'Tick {i.invoice_no}' in page for i in invs[1:]) and "club" in page
    assert "INVOICES_CLUBBED" in _actions(db)


def test_club_label_text_beyond_six_numbers_and_plain_if_any_is_plain(v18, api, db):  # noqa: F811
    nos = [f"X{i}" for i in range(8)]
    assert cs.invoice_numbers_text(nos[:6]) == "X0, X1, X2, X3, X4, X5"
    assert cs.invoice_numbers_text(nos) == "X0, X1, X2, X3, X4 +3 more"
    adm, invs, g = _club(db, api, n=2, count=1)
    cs.set_plain(db, adm, invs[1], True)
    assert cs.label_rows(db, None, cs.label_first_cartons(db, invs[0].id))[0]["plain"] is True


def test_club_refusals(v18, api, db):  # noqa: F811
    adm = _adm(db)
    a, b = _inv(db, api), _inv(db, api, customer="C-VDP01")
    with pytest.raises(BusinessError, match="Club only invoices of one customer"):
        cs.club_invoices(db, adm, [a, b], 2)
    with pytest.raises(BusinessError, match="at least 2"):
        cs.club_invoices(db, adm, [a], 2)
    d = _inv(db, api)
    cs.club_invoices(db, adm, [a, d], 2)
    e = _inv(db, api)
    with pytest.raises(BusinessError, match="already clubbed"):
        cs.club_invoices(db, adm, [a, e], 2)
    with pytest.raises(BusinessError, match="clubbed"):
        cs.label_invoice(db, adm, d, 2)


def test_club_after_own_labels_unprinted_dropped_printed_needs_reason(v18, api, web, db):  # noqa: F811
    adm = _adm(db)
    a, b = _inv(db, api), _inv(db, api)
    old_a = [c.case_code for c in cs.label_invoice(db, adm, a, 2)]
    cs.record_invoice_print(db, adm, a, result="FAILED")             # print started, staff pressed No
    db.commit()
    page = web("admin").post("/labels-desk/club", data={"ids": [a.id, b.id]}).text
    assert "were never printed" in page and 'name="reason"' not in page
    g = cs.club_invoices(db, adm, [a, b], 3)                          # unprinted numbers dropped, no reason asked
    assert len(cs.label_first_cartons(db, a.id)) == 3
    assert all(c.status == CaseStatus.VOID for c in db.scalars(select(DispatchCase).where(DispatchCase.case_code.in_(old_a))))
    cs.unclub(db, adm, g)
    c, d = _inv(db, api), _inv(db, api)
    cs.label_invoice(db, adm, c, 2)
    cs.record_invoice_print(db, adm, c, result="PRINTED")             # real stickers on the cartons
    db.commit()
    page = web("admin").post("/labels-desk/club", data={"ids": [c.id, d.id]}).text
    assert "already printed" in page and 'name="reason"' in page
    with pytest.raises(BusinessError, match="give the reason"):
        cs.club_invoices(db, adm, [c, d], 2)
    g = cs.club_invoices(db, adm, [c, d], 2, reason="same box packed for both")
    assert len(cs.label_first_cartons(db, c.id)) == 2 and cs.active_group(db, d) is g
    db.flush()
    log = db.scalar(select(AuditLog).where(AuditLog.action == "INVOICES_CLUBBED").order_by(AuditLog.id.desc()))
    assert log.reason == "same box packed for both" and c.invoice_no in json.dumps(log.details)


def test_unclub_voids_the_cartons_and_frees_the_invoices(v18, api, db):  # noqa: F811
    adm, invs, g = _club(db, api, n=2, count=3)
    assert cs.unclub(db, adm, g) == 3
    db.expire_all()
    assert all(i.case_group_id is None for i in invs) and not cs.label_first_cartons(db, invs[0].id)
    assert cs.label_invoice(db, adm, invs[1], 2) and "INVOICES_UNCLUBBED" in _actions(db)
    with pytest.raises(BusinessError, match="already undone"):
        cs.unclub(db, adm, g)


def test_gatepass_takes_the_club_together_and_charges_the_cartons_once(v18, api, db):  # noqa: F811
    adm, invs, g = _club(db, api, n=3, count=4)
    cs.record_invoice_print(db, adm, invs[0], result="PRINTED")
    db.commit()
    ids = [i.id for i in invs]
    assert [i.id for i in cs.with_group_mates(db, [invs[1]])][0] == invs[1].id and len(cs.with_group_mates(db, [invs[1]])) == 3
    _, _, problems = ds.plan_gatepass(db, adm, invs[:2], _req(db, ids[:2]))      # splitting the club is refused
    assert any("must go on the same gatepass" in p for p in problems)
    with pytest.raises(BusinessError, match="same gatepass"):
        ds.create_gatepass(db, adm, [invs[2]], _req(db, ids[2:]))
    db.rollback()
    adm = _adm(db)
    invs = [db.get(Invoice, i) for i in ids]
    slip = ds.create_gatepass(db, adm, invs, _req(db, ids))
    assert [ln.cases for ln in slip.lines] == [4, 0, 0] and slip.total_cases == 4 and slip.invoice_count == 3
    assert slip.lines[1].freight == 0 and slip.lines[2].freight == 0 and slip.freight_total == slip.lines[0].freight > 0
    assert len(cs.cases_of(db, slip)) == 4 and {c.invoice_id for c in cs.cases_of(db, slip)} == {ids[0]}
    assert all(i.status == "SLIP_GENERATED" for i in invs)
    paw = [p for p in db.scalars(select(GaragePawati).where(GaragePawati.slip_id == slip.id))]
    assert len(paw) == 1 and paw[0].cartons == 4 and all(i.invoice_no in paw[0].bill_nos for i in invs)
    with pytest.raises(BusinessError, match="clubbed"):
        cs.unclub(db, adm, g)                                                     # no un-club once on a gatepass
    assert walk_out(db, slip) == 3                                                # one trip, all three invoices go out
    db.rollback()


def _slip_with_one_invoice(db, api, boxes=3):
    adm = _adm(db)
    a = _inv(db, api, boxes=boxes)
    cs.label_invoice(db, adm, a, boxes)
    cs.record_invoice_print(db, adm, a, result="PRINTED")
    slip = ds.create_gatepass(db, adm, [a], _req(db, [a.id]))
    return adm, a, slip


def test_late_invoice_inside_an_existing_carton_keeps_the_code_and_lists_both_invoices(v18, api, db):  # noqa: F811
    adm, a, slip = _slip_with_one_invoice(db, api)
    freight_before = slip.freight_total
    first = cs.cases_of(db, slip)[0]
    code = first.case_code
    cs.scan(db, adm, code, slip)                                                   # scanned before the late invoice came
    new = _inv(db, api, boxes=1)
    assert new in late.candidates(db, adm, slip)
    res = late.add_late_invoice(db, adm, slip, new, codes=[code])
    db.expire_all()
    first = db.scalar(select(DispatchCase).where(DispatchCase.case_code == code))
    assert first.status == CaseStatus.SCANNED and first.group_id and new.case_group_id == first.group_id
    assert res["changed"] == [first.id] and res["new"] == []
    assert new.invoice_no in cs.label_rows(db, slip, [first])[0]["inv_text"] and a.invoice_no in cs.label_rows(db, slip, [first])[0]["inv_text"]
    line = next(ln for ln in slip.lines if ln.invoice_id == new.id)
    assert line.cases == 0 and slip.freight_total == freight_before and slip.invoice_count == 2
    assert new.dispatch_slip_id == slip.id and new.status == "SLIP_GENERATED"
    snap = json.dumps(slip.snapshot)
    assert new.invoice_no in snap and a.invoice_no in snap and slip.snapshot["totals"]["invoices"] == 2
    live = [p for p in db.scalars(select(GaragePawati).where(GaragePawati.slip_id == slip.id,
                                                              GaragePawati.status != PawatiStatus.CANCELLED))]
    assert len(live) == 1 and new.invoice_no in live[0].bill_nos and live[0].supersedes_id
    assert "LATE_INVOICE_ADDED" in _actions(db)
    assert len(cs.cases_of(db, slip)) == 3                                         # no new carton
    assert walk_out(db, slip) == 2                                                 # gate: reprint the gatepass first, then out
    db.rollback()


def test_late_invoice_in_new_cartons_are_pending_and_charged_at_the_same_rate(v18, api, web, db):  # noqa: F811
    adm, a, slip = _slip_with_one_invoice(db, api)
    before, total = slip.freight_total, slip.total_cases
    new = _inv(db, api, boxes=2)
    res = late.add_late_invoice(db, adm, slip, new, new_cartons=2)
    db.expire_all()
    cases = cs.cases_of(db, slip)
    fresh = [c for c in cases if c.invoice_id == new.id]
    assert len(fresh) == 2 and all(c.status == CaseStatus.LABEL_PENDING for c in fresh)
    assert slip.total_cases == total + 2 and slip.freight_total > before and cs.labels_pending(db, slip) == 2
    assert {c.consignment_total for c in cases} == {5} and sorted(c.seq_in_consignment for c in cases) == [1, 2, 3, 4, 5]
    assert set(res["changed"]) == {c.id for c in cases}                            # the old labels' "k / n" changed too
    live = [p for p in db.scalars(select(GaragePawati).where(GaragePawati.slip_id == slip.id,
                                                              GaragePawati.status != PawatiStatus.CANCELLED))]
    assert len(live) == 1 and live[0].cartons == 5 and new.invoice_no in live[0].bill_nos
    db.commit()
    w = web("admin")
    page = w.get(f"/gatepass/{slip.id}?late=1&changed={','.join(str(i) for i in res['changed'])}").text
    assert "Add a late invoice" in page and "Reprint changed labels" in page
    sheet = w.get(f"/gatepass/{slip.id}/labels?show=all&ids={','.join(str(i) for i in res['new'])}").text
    assert new.invoice_no in sheet and a.invoice_no not in sheet.split('class="labels"')[1]
    assert walk_out(db, slip) == 2
    db.rollback()


def test_late_invoice_refusals(v18, api, db):  # noqa: F811
    adm, a, slip = _slip_with_one_invoice(db, api)
    other = _inv(db, api, customer="C-VDP01", boxes=1)
    with pytest.raises(BusinessError, match="another customer's"):
        late.add_late_invoice(db, adm, slip, other, new_cartons=1)
    labelled = _inv(db, api, boxes=1)
    cs.label_invoice(db, adm, labelled, 1)
    with pytest.raises(BusinessError, match="already has labels"):
        late.add_late_invoice(db, adm, slip, labelled, new_cartons=1)
    with pytest.raises(BusinessError, match="already on a gatepass"):
        late.add_late_invoice(db, adm, slip, a, new_cartons=1)
    ok = _inv(db, api, boxes=1)
    with pytest.raises(BusinessError, match="Choose one"):
        late.add_late_invoice(db, adm, slip, ok)
    with pytest.raises(BusinessError, match="not on gatepass"):
        late.add_late_invoice(db, adm, slip, ok, codes=[labelled.id and cs.label_first_cartons(db, labelled.id)[0].case_code])
    slip.gate_out_at = utcnow()
    with pytest.raises(BusinessError, match="already left the gate"):
        late.add_late_invoice(db, adm, slip, ok, new_cartons=1)
    slip.gate_out_at = None
    slip.is_void = True
    with pytest.raises(BusinessError, match="void"):
        late.add_late_invoice(db, adm, slip, ok, new_cartons=1)
    db.rollback()


def test_late_invoice_after_the_gatepass_was_printed_needs_a_reprint_before_it_can_leave(v18, api, db):  # noqa: F811
    from app.services import gate_service
    adm, a, slip = _slip_with_one_invoice(db, api)
    gate_service.print_labels(db, adm, slip)
    ds.print_gatepass(db, adm, slip, "PRINT_A5")
    gate_service.print_pawatis(db, adm, slip)
    first = cs.cases_of(db, slip)[0]
    new = _inv(db, api, boxes=1)
    res = late.add_late_invoice(db, adm, slip, new, codes=[first.case_code])
    second = _inv(db, api, boxes=1)                                                # a 2nd late invoice, another carton
    other = cs.cases_of(db, slip)[1]
    late.add_late_invoice(db, adm, slip, second, codes=[other.case_code])
    db.flush()
    assert a.case_group_id == new.case_group_id == second.case_group_id          # one club for the lead, not two
    assert new.invoice_no in cs.label_rows(db, slip, [first])[0]["inv_text"]
    assert second.invoice_no in cs.label_rows(db, slip, [first])[0]["inv_text"]
    assert res["changed"]
    with pytest.raises(BusinessError, match="must be printed|Pawati not printed"):
        gate_service.scan_out(db, adm, slip)                                       # the old printouts are out of date
    db.rollback()


def test_builder_takes_the_club_from_one_picked_invoice_and_makes_the_gatepass(v18, api, web, db):  # noqa: F811
    from app.models import DispatchSlip
    adm, invs, g = _club(db, api, n=2, count=5)                                    # invoices say 2 cartons each, club has 5
    cs.record_invoice_print(db, adm, invs[0], result="PRINTED")
    db.commit()
    osho = db.scalar(select(Transporter).where(Transporter.code == "OSHO"))
    auto = local_auto(db)
    w = web("admin")
    page = w.post("/gatepass/prepare", {"ids": [str(invs[0].id)]}).text           # only the lead was picked
    assert invs[1].invoice_no in page
    form = {"ids": [str(i.id) for i in invs], "mode": "TRANSPORTER", "pickup_mode": "OUTSIDE_AUTO",
            "outside_auto_id": str(auto["outside_auto_id"]), "auto_method": "PER_TRIP", "trip_charge": "300",
            "transporter_id": str(osho.id), f"cases_{invs[0].id}": "5", f"cases_{invs[1].id}": "0",
            f"recv_{invs[0].id}": f"{osho.id}:5", f"recv_{invs[1].id}": f"{osho.id}:0"}
    r = w.post("/gatepass/new", form, follow_redirects=False)
    assert r.status_code == 303, r.text[:400]
    db.expire_all()
    slip = db.scalar(select(DispatchSlip).order_by(DispatchSlip.id.desc()))
    assert [ln.cases for ln in slip.lines] == [5, 0] and len(cs.cases_of(db, slip)) == 5
    assert db.get(Invoice, invs[1].id).transporter_id == osho.id


def test_void_a_gatepass_that_already_went_out(v18, api, db, web):  # noqa: F811
    """v1.9.7: an administrator may void a gatepass after the gate scan; invoices come back, labels made first stay valid."""
    adm, a, slip = _slip_with_one_invoice(db, api)
    assert walk_out(db, slip) == 1 and a.status == "DISPATCHED"
    db.commit()
    page = web("admin").get(f"/gatepass/{slip.id}").text
    assert "already went out" in page and f"/gatepass/{slip.id}/void" in page
    mgr = db.scalar(select(User).where(User.username == "cfa.raipur"))          # CFA manager: may void, not after gate-out
    assert mgr.can("dispatch.void_slip") and not mgr.can("dispatch.cancel_dispatched")
    with pytest.raises(BusinessError, match="only an administrator"):
        ds.void_gatepass(db, mgr, slip, "wrong vehicle went out")
    with pytest.raises(BusinessError, match="Reason"):
        ds.void_gatepass(db, adm, slip, "no")
    assert ds.void_gatepass(db, adm, slip, "wrong vehicle went out") == 1
    db.flush()
    assert slip.is_void and a.status in ("PENDING", "VERIFIED") and a.completed_at is None and a.dispatch_slip_id is None
    cartons = cs.label_first_cartons(db, a.id)
    assert len(cartons) == 3 and {c.status for c in cartons} == {CaseStatus.LABELLED} and all(c.slip_id is None for c in cartons)
    assert db.scalar(select(AuditLog).where(AuditLog.action == "GATEPASS_VOIDED", AuditLog.record_id == slip.id))
    db.rollback()
