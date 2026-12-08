"""v1.9 step 2 - Loading: cartons are scanned INTO A VEHICLE while it is loaded; the scanned invoices become one gatepass.

* `start` opens a Loading for a vehicle; `scan` puts one labelled carton on it (status SCANNED, CaseScan station "loading").
* An invoice is complete when every live label-first carton of it is on the loading. A partial invoice blocks the
  gatepass until the carton is scanned, the invoice is taken off, or the Depot Manager lets it go short (reason).
* Cartons taken off (or left behind) keep `left_loading_id` and wait to be loaded again ("waiting to load").
* The gatepass is made by the EXISTING builder (gatepass_routes) - `link_slip` ties the loading to it afterwards; binding
  keeps the cartons SCANNED, so the guard scans only the gatepass and the Garage Pawatis.
"""
from __future__ import annotations

from collections import OrderedDict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    CaseScan, CaseStatus, DispatchAllocation, DispatchCase, DispatchException, DispatchSlip, DispatchSlipLine, Invoice,
    InvoiceStatus, Loading, User, utcnow,
)
from app.services import audit
from app.services import case_service as cs
from app.services.errors import BusinessError
from app.services.scope import apply_invoice_scope, can_see_invoice, visible_cfas
from app.services.utils import norm_vehicle, to_local, vehicle_looks_valid

MODULE = "LOADING"
STATION = "loading"
SHORT_KIND = "LOAD_SHORT"


# ----------------------------------------------------------------------------- lookups
def get(db: Session, user: User, loading_id: int) -> Loading:
    lo = db.get(Loading, loading_id)
    if lo is None or lo.cfa_id not in {c.id for c in visible_cfas(db, user, active_only=False)}:
        raise BusinessError("Loading not found")
    return lo


def open_loadings(db: Session, user: User) -> list[Loading]:
    ids = [c.id for c in visible_cfas(db, user, active_only=False)]
    return list(db.scalars(select(Loading).where(Loading.cfa_id.in_(ids), Loading.status == Loading.OPEN)
                           .order_by(Loading.id.desc())))


def _on(db: Session, lo: Loading) -> list[DispatchCase]:
    db.flush()  # the session does not autoflush
    return list(db.scalars(select(DispatchCase).where(DispatchCase.loading_id == lo.id,
                                                      DispatchCase.status != CaseStatus.VOID)
                           .order_by(DispatchCase.invoice_id, DispatchCase.seq_in_invoice)))


def _require_open(lo: Loading) -> None:
    if lo.status != Loading.OPEN:
        raise BusinessError(f"Loading {lo.number} is {lo.status.lower()} - open a new one")


def _many(los) -> list[Loading]:
    return [los] if isinstance(los, Loading) else list(los)


def plan_loading_ids(fields: dict | None) -> list[int]:
    """The loadings a vehicle plan was saved from: loading_id, plus with_ids (v1.9.10: other loads of the vehicle)."""
    f = fields or {}
    raw = [f.get("loading_id"), *str(f.get("with_ids") or "").split(",")]
    return [int(x) for x in raw if x and str(x).strip().isdigit()]


def plan_of(db: Session, lo: Loading):
    """The vehicle plan saved from this loading (Planned Loads), while it waits for its gatepass."""
    from app.models import LoadPlan
    for p in db.scalars(select(LoadPlan).where(LoadPlan.status.in_([LoadPlan.OPEN, "MAKING"]))):
        if lo.id in plan_loading_ids(p.fields):
            return p
    return None


def same_vehicle(db: Session, user: User, lo: Loading) -> list[Loading]:
    """v1.9.10: the other open loads of this vehicle at this depot (several loaders) - offered on one gate pass."""
    key = norm_vehicle(lo.vehicle_no)
    return [o for o in open_loadings(db, user)
            if o.id != lo.id and o.cfa_id == lo.cfa_id and norm_vehicle(o.vehicle_no) == key and plan_of(db, o) is None]


def with_others(db: Session, user: User, lo: Loading, ids) -> list[Loading]:
    """lo plus the chosen other loads; each must be an open load of the same vehicle and depot."""
    others = {o.id: o for o in same_vehicle(db, user, lo)}
    out = [lo]
    for i in dict.fromkeys(ids or []):
        if i == lo.id:
            continue
        if i not in others:
            raise BusinessError(f"L-{i:04d} is not an open load of vehicle {lo.vehicle_no} - open the gate pass again")
        out.append(others[i])
    return out


def _held_by_plan(db: Session, inv: Invoice) -> int | None:
    """The open vehicle plan (made from Ready to Load, not from a loading) that already holds this invoice or its club."""
    from app.models import LoadPlan
    ids = {i.id for i in cs.with_group_mates(db, [inv])}
    for p in db.scalars(select(LoadPlan).where(LoadPlan.status.in_([LoadPlan.OPEN, "MAKING"]))):
        if not (p.fields or {}).get("loading_id") and ids & set(p.invoice_ids or []):
            return p.id
    return None


def _require_unplanned(db: Session, lo: Loading) -> None:
    p = plan_of(db, lo)
    if p is not None:
        raise BusinessError(f"{lo.number} is saved as vehicle plan #{p.id} - cancel the plan (Planned Loads) to change "
                            "the load")


def summary(db: Session, lo) -> list[dict]:
    """Per invoice on the loading (or on several loads together): {invoice, scanned, total, complete, short}."""
    los = _many(lo)
    per: "OrderedDict[int, dict]" = OrderedDict()
    for c in (c for x in los for c in _on(db, x)):
        if c.invoice_id not in per:
            total = len(cs.label_first_cartons(db, c.invoice_id))
            per[c.invoice_id] = {"invoice": c.invoice, "scanned": 0, "total": total}
        per[c.invoice_id]["scanned"] += 1
    shorts = {i for x in los for i in (x.short_ids or [])}
    for r in per.values():
        r["short"] = r["invoice"].id in shorts and r["scanned"] < r["total"]
        r["complete"] = r["scanned"] >= r["total"] or r["short"]
    return list(per.values())


# ----------------------------------------------------------------------------- start / scan / remove
class OddVehicle(BusinessError):
    """v1.9.10: the number does not look like a registration number - the loader confirms it before the loading opens."""


def start(db: Session, user: User, vehicle_no: str, cfa_id: int | None = None, *, confirmed: bool = False) -> Loading:
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to load vehicles")
    veh = norm_vehicle(vehicle_no) or ""  # v1.9.10: no spaces or dashes, so loads of one vehicle match
    if len(veh) < 4:
        raise BusinessError("Type the vehicle number (for example MH40AB1234)")
    if len(veh) > 20:
        raise BusinessError("Vehicle number is too long")
    if not confirmed and not vehicle_looks_valid(veh):
        raise OddVehicle(f"{veh} does not look like a vehicle number (like CG04JC8381 - is there a letter O in place of "
                         "a zero?). Correct it, or tick \"The number is right\" and start again")
    cfas = visible_cfas(db, user)
    cfa = next((c for c in cfas if c.id == cfa_id), None) if cfa_id else (cfas[0] if len(cfas) == 1 else None)
    if cfa is None:
        raise BusinessError("Choose the depot for this loading" if len(cfas) > 1 else "No depot is available")
    lo = Loading(cfa_id=cfa.id, vehicle_no=veh, status=Loading.OPEN, short_ids=[], created_by_id=user.id)
    db.add(lo)
    db.flush()
    audit.log(db, user, "LOADING_STARTED", MODULE, record_type="Loading", record_id=lo.id, ref=lo.number,
              details={"vehicle": veh})
    return lo


def _record(db: Session, user: User, code: str, case: DispatchCase | None, result: str) -> None:
    db.add(CaseScan(slip_id=None, case_id=case.id if case else None, scanned_code=(code or "")[:60], result=result,
                    scanned_by_id=user.id, station=STATION))
    db.flush()


def _refuse(db, user, code, case, result, message) -> dict:
    _record(db, user, code, case, result)
    return {"ok": False, "result": result, "message": message, "case": case}


def _find(db: Session, user: User, raw: str):
    """-> (case, refusal result, message)"""
    if not cs.is_valid(raw):
        return None, "INVALID", "Not a CTDMS carton code (misread? scan again)"
    if cs.is_training(raw) and not cs._training():
        return None, "TRAINING", "TRAINING label - not valid for real goods"
    case = cs.find_case(db, raw)
    if case is None or not can_see_invoice(user, case.invoice):
        return None, "UNKNOWN", "Unknown carton code - do not load"
    return case, None, ""


def scan(db: Session, user: User, lo: Loading, code: str) -> dict:
    """One carton scanned onto the loading. Always recorded; returns {ok, result, message, case}."""
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to load vehicles")
    _require_open(lo)
    _require_unplanned(db, lo)
    raw = (code or "").strip()
    case, res, msg = _find(db, user, raw)
    if case is None:
        return _refuse(db, user, raw, None, res, msg)
    inv = case.invoice
    tag = f"{inv.invoice_no} carton {case.seq_in_invoice}"
    if case.status == CaseStatus.VOID:
        return _refuse(db, user, raw, case, "VOID", f"VOID label - this carton was cancelled ({tag})")
    if not case.label_first:
        return _refuse(db, user, raw, case, "NOT_LABEL_FIRST", f"{tag} was not made at Labels to Print")
    if case.status == CaseStatus.LABEL_PENDING:
        return _refuse(db, user, raw, case, "NOT_PRINTED", f"{tag}: label not printed - print it first")
    if case.status == CaseStatus.DISPATCHED:
        return _refuse(db, user, raw, case, "ALREADY_OUT", f"{tag} has already gone out")
    if case.slip_id is not None:
        slip = db.get(DispatchSlip, case.slip_id)
        return _refuse(db, user, raw, case, "ON_GATEPASS", f"{tag} is already on gate pass {slip.dispatch_no}")
    if case.loading_id == lo.id:
        return _refuse(db, user, raw, case, "DUPLICATE", f"Already scanned - {tag} is on {lo.number}")
    if case.loading_id is not None:
        other = db.get(Loading, case.loading_id)
        if other is not None and other.status == Loading.OPEN:
            return _refuse(db, user, raw, case, "OTHER_LOADING",
                           f"{tag} belongs to {other.number} - {other.vehicle_no}")
    if inv.cfa_id != lo.cfa_id:
        return _refuse(db, user, raw, case, "OTHER_DEPOT", f"{tag} belongs to another depot")
    if inv.status not in InvoiceStatus.PRE_SLIP:
        return _refuse(db, user, raw, case, "ON_GATEPASS",
                       f"Invoice {inv.invoice_no} is already on a gate pass ({inv.status_label}) - this carton cannot be loaded again")
    held = _held_by_plan(db, inv)
    if held:   # v1.9.2: refused now, not after the truck is loaded
        return _refuse(db, user, raw, case, "IN_PLAN",
                       f"Invoice {inv.invoice_no} is in vehicle plan #{held} (Planned Loads) - make its gate pass there, "
                       "or the Depot Manager cancels that plan first")
    case.loading_id, case.loaded_at = lo.id, utcnow()
    case.status = CaseStatus.SCANNED
    _record(db, user, raw, case, "OK")
    row = next(r for r in summary(db, lo) if r["invoice"].id == inv.id)
    return {"ok": True, "result": "OK", "case": case,
            "message": f"{inv.invoice_no}: carton {case.seq_in_invoice} of {row['total']} loaded on {lo.number} "
                       f"({row['scanned']}/{row['total']})"}


def _take_back(case: DispatchCase, lo: Loading) -> None:
    case.loading_id, case.left_loading_id = None, lo.id
    if case.status == CaseStatus.SCANNED:
        case.status = CaseStatus.LABELLED


def remove(db: Session, user: User, lo: Loading, code: str) -> dict:
    """Remove mode: a scanned carton comes off the loading and waits to be loaded again."""
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to load vehicles")
    _require_open(lo)
    _require_unplanned(db, lo)
    raw = (code or "").strip()
    case, res, msg = _find(db, user, raw)
    if case is None:
        return _refuse(db, user, raw, None, res, msg)
    if case.loading_id != lo.id or case.slip_id is not None:
        return _refuse(db, user, raw, case, "NOT_ON_LOADING",
                       f"{case.invoice.invoice_no} carton {case.seq_in_invoice} is not on {lo.number}")
    _take_back(case, lo)
    _record(db, user, raw, case, "REMOVED")
    audit.log(db, user, "LOADING_CARTON_REMOVED", MODULE, record_type="Loading", record_id=lo.id, ref=lo.number,
              field="CARTON", old=case.case_code, details={"invoice": case.invoice.invoice_no})
    return {"ok": True, "result": "REMOVED", "case": case,
            "message": f"{case.invoice.invoice_no} carton {case.seq_in_invoice} taken off {lo.number} - waiting to load"}


def take_off(db: Session, user: User, lo: Loading, invoice_id: int) -> int:
    """The whole invoice comes off the loading (all its cartons wait to be loaded again)."""
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to load vehicles")
    _require_open(lo)
    _require_unplanned(db, lo)
    cartons = [c for c in _on(db, lo) if c.invoice_id == invoice_id]
    if not cartons:
        raise BusinessError("That invoice is not on this loading")
    for c in cartons:
        _take_back(c, lo)
    lo.short_ids = [i for i in (lo.short_ids or []) if i != invoice_id]
    audit.log(db, user, "LOADING_INVOICE_TAKEN_OFF", MODULE, record_type="Loading", record_id=lo.id, ref=lo.number,
              details={"invoice": cartons[0].invoice.invoice_no, "cartons": len(cartons)})
    return len(cartons)


def cancel(db: Session, user: User, lo: Loading, reason: str | None = None) -> int:
    if not user.can("load.plan"):
        raise BusinessError("Only the Depot Manager can cancel a loading")
    _require_open(lo)
    _require_unplanned(db, lo)
    cartons = _on(db, lo)
    for c in cartons:
        _take_back(c, lo)
    lo.status = Loading.CANCELLED
    audit.log(db, user, "LOADING_CANCELLED", MODULE, record_type="Loading", record_id=lo.id, ref=lo.number,
              reason=reason, details={"cartons": len(cartons)})
    return len(cartons)


# ----------------------------------------------------------------------------- short load (Depot Manager)
def let_go_short(db: Session, user: User, lo: Loading, invoice_id: int, reason: str) -> None:
    if not user.can("load.plan") or not user.can("exception.approve"):
        raise BusinessError("Only the Depot Manager can let an invoice go short")
    _require_open(lo)
    _require_unplanned(db, lo)
    if len((reason or "").strip()) < 5:
        raise BusinessError("Give the reason (at least 5 characters) - it is written to the audit log")
    row = next((r for r in summary(db, lo) if r["invoice"].id == invoice_id), None)
    if row is None:
        raise BusinessError("That invoice is not on this loading")
    if row["scanned"] >= row["total"]:
        raise BusinessError("Every carton of this invoice is loaded - nothing is short")
    inv = row["invoice"]
    db.add(DispatchException(kind=SHORT_KIND, invoice_id=inv.id, user_id=user.id,
                             reason=f"{row['scanned']} of {row['total']} cartons loaded on {lo.number}: {reason.strip()}"))
    lo.short_ids = list(lo.short_ids or []) + [inv.id]
    db.flush()
    audit.log(db, user, "LOADING_SHORT", MODULE, record_type="Loading", record_id=lo.id, ref=lo.number, reason=reason,
              field="CARTONS", old=row["total"], new=row["scanned"], details={"invoice": inv.invoice_no})


# ----------------------------------------------------------------------------- the gatepass
def check_ready(db: Session, lo) -> list[dict]:
    """Rows of the loading(s) when they can become a gatepass; BusinessError naming the partial invoices otherwise.
    v1.9.10: with several loads of one vehicle an invoice is complete when its cartons are on them together."""
    for x in _many(lo):
        _require_open(x)
    rows = summary(db, lo)
    if not rows:
        raise BusinessError("Nothing is loaded yet - scan the cartons first")
    partial = [r for r in rows if not r["complete"]]
    if partial:
        raise BusinessError("; ".join(
            f"{r['invoice'].invoice_no}: {r['total'] - r['scanned']} carton{'s' if r['total'] - r['scanned'] != 1 else ''} not loaded"
            for r in partial))
    return rows


def prepare_gatepass(db: Session, user: User, lo) -> dict:
    """Before the builder opens: refuse partial invoices; a short invoice's carton count becomes what is loaded
    (the Depot Manager approved it). Returns {ids, cases:{invoice_id: n}}. lo: one loading or several (same vehicle)."""
    if not user.can("load.plan"):
        raise BusinessError("Only the Depot Manager can make the gate pass from a loading")
    rows = check_ready(db, lo)
    names = " + ".join(x.number for x in _many(lo))
    for r in rows:
        inv = r["invoice"]
        if r["short"] and inv.boxes != r["scanned"]:
            audit.log(db, user, "OVERRIDE_APPLIED", "OVERRIDE", record_type="Invoice", record_id=inv.id,
                      ref=inv.invoice_no, field="BOXES", old=inv.boxes, new=r["scanned"],
                      reason=f"Short load on {names}")
            inv.boxes_source, inv.boxes = "OVERRIDE", r["scanned"]
    mates = [i for i in cs.with_group_mates(db, [r["invoice"] for r in rows]) if i.id not in {r["invoice"].id for r in rows}]
    return {"ids": [r["invoice"].id for r in rows] + [i.id for i in mates],   # a club's other invoices ride along
            "cases": {**{r["invoice"].id: r["scanned"] for r in rows}, **{i.id: 0 for i in mates}}}


def _ids(raw) -> list[int]:
    return [int(x) for x in str(raw or "").split(",") if x.strip().isdigit()]


def precheck(db: Session, user: User, loading_id: int, with_ids=(), opened_with=None) -> list[Loading]:
    """Before the builder creates the gatepass: the loading(s) are open, in scope, of one vehicle, and have no partial
    invoice. opened_with (v1.9.10): the invoices the gate pass form was opened with - a carton scanned onto the loads
    after that (a new invoice) refuses the gate pass instead of silently staying off it."""
    if not user.can("load.plan"):
        raise BusinessError("Only the Depot Manager can make the gate pass from a loading")
    los = with_others(db, user, get(db, user, loading_id), _ids(with_ids) if isinstance(with_ids, str) else with_ids)
    rows = check_ready(db, los)
    if opened_with is not None:
        known = set(_ids(opened_with) if isinstance(opened_with, str) else opened_with)
        new = [r["invoice"].invoice_no for r in rows if r["invoice"].id not in known]
        if new:
            raise BusinessError(f"{' + '.join(x.number for x in los)} changed after the gate pass was opened ("
                                f"{', '.join(new)} scanned since) - press Make gate pass on the loading again")
    return los


def link_slip(db: Session, user: User, lo, slip: DispatchSlip) -> None:
    """The builder made `slip` from this loading (or several loads of one vehicle): tie them together.
    Raises BusinessError (the builder rolls back)."""
    los = _many(lo)
    by_id = {x.id: x for x in los}
    names = " + ".join(x.number for x in los)
    on = [c for x in los for c in _on(db, x)]
    slip_invs = {ln.invoice_id for ln in slip.lines}
    loaded = {i.id for i in cs.with_group_mates(db, list({c.invoice_id: c.invoice for c in on}.values()))}
    if not slip_invs <= loaded:
        raise BusinessError("The gatepass has an invoice that is not loaded on " + names)
    for c in on:
        if c.invoice_id not in slip_invs:   # the invoice was dropped in the builder: its cartons come off
            _take_back(c, by_id[c.loading_id])
        elif c.slip_id != slip.id:
            raise BusinessError(f"Carton {c.case_code} was not tied to the gatepass - try again")
    for x in los:
        for inv_id in slip_invs & set(x.short_ids or []):   # short invoices: the cartons left behind keep waiting
            for c in cs.label_first_cartons(db, inv_id):
                if c.loading_id is None:
                    c.left_loading_id = x.id
    slip.verified_cases = len([c for c in on if c.invoice_id in slip_invs])  # already scanned while loading
    for x in los:
        x.slip_id, x.status = slip.id, Loading.MADE
        audit.log(db, user, "LOADING_MADE", MODULE, record_type="Loading", record_id=x.id, ref=x.number,
                  details={"dispatch_no": slip.dispatch_no, "vehicle": x.vehicle_no, "invoices": len(slip_invs),
                           **({"together_with": [y.number for y in los if y is not x]} if len(los) > 1 else {})})


# ----------------------------------------------------------------------------- waiting to load
def waiting(db: Session, user: User) -> "OrderedDict[str, dict]":
    """Cartons taken off a loading and not on one again, by area: {area: {invoices: {inv_id: n}, cartons, left}}."""
    db.flush()
    stmt = apply_invoice_scope(select(DispatchCase).join(Invoice, Invoice.id == DispatchCase.invoice_id), user).where(
        DispatchCase.left_loading_id.is_not(None), DispatchCase.slip_id.is_(None), DispatchCase.loading_id.is_(None),
        DispatchCase.label_first.is_(True), DispatchCase.status != CaseStatus.VOID,
        Invoice.dispatch_slip_id.is_(None))  # shortcut: a short invoice's leftovers stay with its gate pass (exception)
    out: "OrderedDict[str, dict]" = OrderedDict()
    for c in db.scalars(stmt.order_by(DispatchCase.invoice_id, DispatchCase.seq_in_invoice)):
        area = c.invoice.location.name if c.invoice.location else "No area"
        g = out.setdefault(area, {"invoices": OrderedDict(), "cartons": 0, "left": None, "left_from": None})
        g["invoices"].setdefault(c.invoice_id, {"invoice": c.invoice, "cartons": 0})["cartons"] += 1
        g["cartons"] += 1
        if g["left"] is None or (c.loaded_at and c.loaded_at > g["left"]):
            g["left"], g["left_from"] = c.loaded_at, c.left_loading_id
    for g in out.values():
        g["left"] = to_local(g["left"])  # stored in UTC; shown as the depot's own date
    return OrderedDict(sorted(out.items()))


def banners(db: Session, user: User, lo: Loading) -> list[str]:
    """Open loading has an invoice for an area that also has waiting cartons: tell the loader."""
    p = plan_of(db, lo)
    head = [f"Saved as vehicle plan #{p.id}: an operator or the Depot Manager makes the gate pass from Planned Loads. "
            "Cancel the plan there to change this load."] if p else []
    wait = waiting(db, user)
    areas = {r["invoice"].location.name if r["invoice"].location else "No area" for r in summary(db, lo)}
    out = []
    for area, g in wait.items():
        if area in areas:
            left = f" (left from L-{g['left_from']:04d}" + (f" on {g['left']:%d %b}" if g["left"] else "") + ")" \
                if g["left_from"] else ""
            n = len(g["invoices"])
            out.append(f"Also waiting for {area}: {n} invoice{'s' if n != 1 else ''}, {g['cartons']} "
                       f"carton{'s' if g['cartons'] != 1 else ''}{left}. Scan them to load.")
    return head + out


# ----------------------------------------------------------------------------- garage default
def last_garage(db: Session, inv: Invoice, cache: dict | None = None) -> int | None:
    """Transporter last used for this invoice's delivery location (a default only - staff can change it)."""
    key = (inv.customer_location_id, None if inv.customer_location_id else inv.location_id)
    if cache is not None and key in cache:
        return cache[key]
    stmt = (select(DispatchAllocation.receiving_transporter_id, DispatchSlip.transporter_id)
            .select_from(DispatchSlipLine)
            .join(DispatchSlip, DispatchSlip.id == DispatchSlipLine.slip_id)
            .join(Invoice, Invoice.id == DispatchSlipLine.invoice_id)
            .outerjoin(DispatchAllocation, DispatchAllocation.line_id == DispatchSlipLine.id)
            .where(DispatchSlip.is_void.is_(False), Invoice.id != inv.id, DispatchSlip.cfa_id == inv.cfa_id))
    if inv.customer_location_id:
        stmt = stmt.where(Invoice.customer_location_id == inv.customer_location_id)
    else:
        stmt = stmt.where(Invoice.customer_location_id.is_(None), Invoice.location_id == inv.location_id)
    row = db.execute(stmt.order_by(DispatchSlip.id.desc(), DispatchAllocation.id.desc()).limit(1)).first()
    tid = (row[0] or row[1]) if row else None
    if cache is not None:
        cache[key] = tid
    return tid
