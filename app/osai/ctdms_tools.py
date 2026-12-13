"""OSAI Helper's CTDMS tools (phase 1: read-only, trust auto) and its two screen tools.

Rules every tool follows:
* scope first - the same scope checks as the screens (apply_invoice_scope, apply_slip_scope, visible_cfas...), so the
  agent never sees more than the person asking
* totals, rankings and comparisons are worked out HERE (the AI only sees amounts as stand-ins and must not add them up)
* field names matter: privacy.py lets public fields through, turns sensitive ones into stand-ins and DROPS any other
  field - free text such as remarks and reasons never goes to the AI
* `_sources` = links to the records used (shown under the answer, never sent to the AI)
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select

from app.config import get_settings
from app.models import (
    AuditLog, CaseScan, CaseStatus, CFA, Company, Customer, DispatchCase, DispatchException, DispatchSlip, ExceptionCode, Invoice, InvoiceStatus, Loading, Location,
    OutsideAuto, Transporter, TransporterRate, User,
)
from app.models.freight import RateStatus
from app.osai.registry import MANAGER, OWNER, Context, level_of, register
from app.services.scope import apply_invoice_scope, apply_slip_scope, can_see_invoice, visible_cfas, visible_customers
from app.services.utils import money, norm_vehicle, to_local

S = InvoiceStatus
STATES = {"waiting": S.PRE_SLIP, "on_gatepass": [S.SLIP_GENERATED, S.SLIP_PRINTED], "gone_out": [S.DISPATCHED]}


# ----------------------------------------------------------------------------- small helpers
def _d(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _words(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _pick(rows: list, text: str, name=lambda r: r.name):
    """Best match for what the person typed: exact name, then the name containing it, then all its words."""
    from app.osai.translit import DEVANAGARI, same_name
    if DEVANAGARI.search(text or ""):              # typed / spoken in Hindi script: match by sound
        same = [r for r in rows if same_name(text, name(r))]
        return (same[0], []) if len(same) == 1 else (None, same[:6])
    t = _words(text)
    if not t:
        return None, []
    exact = [r for r in rows if _words(name(r)) == t]
    if exact:
        return exact[0], []
    contains = [r for r in rows if t in _words(name(r))]
    if len(contains) == 1:
        return contains[0], []
    words = [r for r in rows if all(w in _words(name(r)).split() or w in _words(name(r)) for w in t.split())]
    cands = contains or words
    if len(cands) == 1:
        return cands[0], []
    return None, cands[:6]


def _cust(ctx, text):
    return _pick(visible_customers(ctx.db, ctx.user), text)


def _company(ctx, text):
    from app.services.scope import visible_companies
    rows = visible_companies(ctx.db, ctx.user, active_only=False)
    hit = next((c for c in rows if (c.code or "").lower() == (text or "").strip().lower()), None)
    return (hit, []) if hit else _pick(rows, text)


def _transporter(ctx, text):
    return _pick(list(ctx.db.scalars(select(Transporter))), text)


def _area(ctx, text):
    return _pick(list(ctx.db.scalars(select(Location))), text)


def _ask_back(kind: str, cands: list, typed: str) -> dict:
    """Two or more matches: the AI asks the person which one (names go out as stand-ins)."""
    if not cands:
        return {"found": 0, "note": f"No {kind} matches '{typed}'"}
    key = {"customer": "customer", "principal": "principal", "transporter": "transporter"}.get(kind, "label")
    return {"found": 0, "question": f"Which {kind}?", key: [c.name for c in cands]}


def _utc(d: date, end=False) -> datetime:
    tz = ZoneInfo(get_settings().timezone)
    loc = datetime.combine(d, time.max if end else time.min).replace(tzinfo=tz)
    return loc.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _dt_local(s: str | None) -> datetime | None:
    """'2026-12-04T19:30' (India time) -> UTC naive."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace(" ", "T")[:16])
    except ValueError:
        return None
    return dt.replace(tzinfo=ZoneInfo(get_settings().timezone)).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _people(db) -> dict:
    return {u.username: (u.full_name or u.username) for u in db.scalars(select(User))}


DATE_PROPS = {"date_from": {"type": "string", "description": "YYYY-MM-DD (from)"},
              "date_to": {"type": "string", "description": "YYYY-MM-DD (to, inclusive). Left out = the same day as "
                          "date_from (ONE day). For a range up to today, pass today as date_to."}}


# ----------------------------------------------------------------------------- invoices
@register("find_invoices",
          "Find invoices: by invoice number, customer, principal (company), transporter, delivery area, date range and "
          "state (waiting = not on a gate pass yet, on_gatepass = gate pass made, gone_out = dispatched). Returns the "
          "list (newest first) and the totals already added up.",
          {"type": "object", "properties": {
              "invoice_no": {"type": "string", "description": "the whole number or a part of it"},
              "customer": {"type": "string"}, "principal": {"type": "string"}, "transporter": {"type": "string"},
              "area": {"type": "string", "description": "delivery area / location, e.g. Bilaspur"},
              **DATE_PROPS,
              "date_basis": {"type": "string", "enum": ["invoice", "dispatch"],
                             "description": "which date the range is on (default invoice; use dispatch for 'gaya/went')"},
              "state": {"type": "string", "enum": ["waiting", "on_gatepass", "gone_out", "any"]},
              "limit": {"type": "integer", "description": "rows to list, max 40"}}})
def find_invoices(ctx: Context, invoice_no=None, customer=None, principal=None, transporter=None, area=None,
                  date_from=None, date_to=None, date_basis=None, state=None, limit=None):
    db, user = ctx.db, ctx.user
    stmt = apply_invoice_scope(select(Invoice), user).where(Invoice.status != S.CANCELLED)
    for kind, text, fn, col in (("customer", customer, _cust, Invoice.customer_id),
                                ("principal", principal, _company, Invoice.company_id),
                                ("transporter", transporter, _transporter, Invoice.transporter_id),
                                ("area", area, _area, Invoice.location_id)):
        if text:
            hit, cands = fn(ctx, text)
            if hit is None:
                return _ask_back(kind, cands, text)
            stmt = stmt.where(col == hit.id)
    if invoice_no:
        stmt = stmt.where(Invoice.invoice_no.ilike(f"%{invoice_no.strip()}%"))
    if state == "gone_out" and not date_basis:
        date_basis = "dispatch"                      # "what went yesterday" is about the day it went, not the bill date
    col = Invoice.dispatch_date if date_basis == "dispatch" else Invoice.invoice_date
    if _d(date_from):
        stmt = stmt.where(col >= _d(date_from))
    if _d(date_to):
        stmt = stmt.where(col <= _d(date_to))
    if state in STATES:
        stmt = stmt.where(Invoice.status.in_(STATES[state]))
    sub = stmt.subquery()
    n, cases, freight = db.execute(select(func.count(), func.coalesce(func.sum(sub.c.boxes), 0),
                                          func.coalesce(func.sum(sub.c.freight_amount), 0))).one()
    lim = max(1, min(int(limit or 25), 40))
    invs = list(db.scalars(stmt.order_by(Invoice.invoice_date.desc(), Invoice.id.desc()).limit(lim)))
    rows = [{"invoice_no": i.invoice_no, "invoice_date": i.invoice_date.isoformat(),
             "dispatch_date": i.dispatch_date.isoformat() if i.dispatch_date else None,
             "customer": i.customer.name, "area": i.location.name if i.location else None,
             "principal": i.company.name, "cases": i.boxes, "state": i.status_label, "gatepass": i.dispatch_no,
             "transporter": i.transporter.name if i.transporter else None, "freight": i.freight_amount} for i in invs]
    return {"found": int(n), "total": {"invoices": int(n), "cases": int(cases or 0), "freight": money(freight)},
            "rows": rows, "more": max(0, int(n) - len(rows)),
            "basis": "dispatch date" if date_basis == "dispatch" else "invoice date",
            "_sources": [{"label": f"Invoice {i.invoice_no}", "url": f"/invoices/{i.id}"} for i in invs]}


# ----------------------------------------------------------------------------- freight totals
GROUPS = {"principal": "company-freight", "customer": "customer-freight", "transporter": "transporter",
          "area": "location-freight", "day": "invoice-freight", "month": "company-freight"}


@register("freight_summary",
          "Transport cost (freight) totals, grouped by principal, transporter, area, customer, day or month, for a date "
          "range (default: this month). Same numbers as the CTDMS reports (Company-wise etc., invoice date). Use it for "
          "'kitna bhada / kharcha laga' and 'sabse zyada carton kahan gaye'. Rankings come already sorted: by freight, "
          "or by cases with sort_by=cases.",
          {"type": "object", "properties": {
              "group_by": {"type": "string", "enum": ["principal", "transporter", "area", "customer", "day", "month"]},
              "sort_by": {"type": "string", "enum": ["freight", "cases"]},
              **DATE_PROPS,
              "principal": {"type": "string"}, "transporter": {"type": "string"}, "area": {"type": "string"},
              "customer": {"type": "string"}}})
def freight_summary(ctx: Context, group_by="principal", date_from=None, date_to=None, principal=None, transporter=None,
                    area=None, customer=None, sort_by="freight"):
    from app.services import reports as rp
    db, user = ctx.db, ctx.user
    today = ctx.today or date.today()
    f = rp.Filters(date_from=_d(date_from) or today.replace(day=1), date_to=_d(date_to) or today)
    for kind, text, fn, attr in (("principal", principal, _company, "company_id"),
                                 ("transporter", transporter, _transporter, "transporter_id"),
                                 ("area", area, _area, "location_id"), ("customer", customer, _cust, "customer_id")):
        if text:
            hit, cands = fn(ctx, text)
            if hit is None:
                return _ask_back(kind, cands, text)
            setattr(f, attr, hit.id)
    g = group_by if group_by in GROUPS else "principal"
    keycol = {"principal": Company.name, "customer": Customer.name, "transporter": Transporter.name,
              "area": Location.name, "day": Invoice.invoice_date,
              "month": rp.month_expr(db, Invoice.invoice_date)}[g]
    joins = {"principal": [Company], "customer": [Customer], "area": [(Location, Invoice.location_id == Location.id)],
             "transporter": [(Transporter, Invoice.transporter_id == Transporter.id)], "day": [], "month": []}[g]
    rows = rp._grouped(db, user, f, [("k", keycol)], joins)
    rows.sort(key=lambda r: (r["boxes"] or 0) if sort_by == "cases" else (r["freight"] or 0), reverse=True)
    label = {"principal": "principal", "customer": "customer", "transporter": "transporter", "area": "area",
             "day": "date", "month": "month"}[g]
    groups = [{"rank": i + 1, label: (r["k"].isoformat() if isinstance(r["k"], date) else r["k"]),
               "invoices": r["invoices"], "cases": r["boxes"], "freight": r["freight"],
               "per_case": r["freight_per_box"]} for i, r in enumerate(rows)]
    tot_cases = sum(r["boxes"] for r in rows)
    tot_freight = money(sum((r["freight"] or Decimal(0)) for r in rows))
    return {"found": len(groups), "group_by": g, "date_from": f.date_from.isoformat(), "date_to": f.date_to.isoformat(),
            "basis": "invoice date (as the Company-wise report)", "groups": groups[:40],
            "total": {"invoices": sum(r["invoices"] for r in rows), "cases": tot_cases, "freight": tot_freight,
                      "per_case": money(tot_freight / tot_cases) if tot_cases else None},
            "_sources": [{"label": "Report: " + GROUPS[g].replace("-", " "), "url": f"/reports/{GROUPS[g]}?{f.query()}"}]}


# ----------------------------------------------------------------------------- rates
@register("get_rate",
          "The transporter rate card: rate per case for a transporter and delivery area on a date (default today), "
          "with when it started, the previous rate and any later (future or waiting-for-approval) one.",
          {"type": "object", "properties": {"transporter": {"type": "string"}, "area": {"type": "string"},
                                            "on_date": {"type": "string", "description": "YYYY-MM-DD"}},
           "required": ["transporter"]})
def get_rate(ctx: Context, transporter=None, area=None, on_date=None):
    from app.services import transporter_rate_service as trs
    db = ctx.db
    tr, cands = _transporter(ctx, transporter or "")
    if tr is None:
        return _ask_back("transporter", cands, transporter or "")
    day = _d(on_date) or ctx.today or date.today()
    stmt = select(TransporterRate).where(TransporterRate.transporter_id == tr.id)
    if area:
        loc, lc = _area(ctx, area)
        if loc is None:
            return _ask_back("area", lc, area)
        stmt = stmt.where(TransporterRate.location_id == loc.id)
    rows = list(db.scalars(stmt.order_by(TransporterRate.location_id, TransporterRate.effective_from)))
    if not rows:
        return {"found": 0, "transporter": tr.name, "note": "No rate on this transporter's rate card" +
                (f" for {area}" if area else ""), "_sources": [{"label": f"Rate card {tr.name}", "url": f"/rate-cards/{tr.id}"}]}
    items = []
    for r in rows:
        cur = r.status == RateStatus.APPROVED and r.covers(day)
        items.append({"area": r.location.name, "rate": r.rate_per_case, "effective_from": r.effective_from.isoformat(),
                      "effective_to": r.effective_to.isoformat() if r.effective_to else None,
                      "rate_status": r.status, "is_current": cur,
                      "scope": r.scope_label})
    return {"found": len(items), "transporter": tr.name, "date": day.isoformat(), "items": items[-30:],
            "note": "is_current = the approved rate used on that date",
            "_sources": [{"label": f"Rate card {tr.name}", "url": f"/rate-cards/{tr.id}"}]}


# ----------------------------------------------------------------------------- gate passes, loads, TBB
def _slip_by_number(ctx, number: str):
    t = (number or "").strip().upper()
    stmt = apply_slip_scope(select(DispatchSlip), ctx.user)
    slip = ctx.db.scalar(stmt.where(func.upper(DispatchSlip.dispatch_no) == t))
    if slip is None and re.fullmatch(r"\d{1,6}", t):
        slip = ctx.db.scalar(stmt.where(DispatchSlip.dispatch_no.like(f"%/{int(t):05d}")).order_by(DispatchSlip.id.desc()))
    return slip


@register("get_gatepass",
          "One gate pass by its number (DS/RPR/2627/00016 or just 16 / 00016): what is on it, who carries it, vehicle, "
          "cases, gone out or not, void, the loads it was made from and the charges.",
          {"type": "object", "properties": {"number": {"type": "string"}}, "required": ["number"]})
def get_gatepass(ctx: Context, number=None):
    from app.services import dispatch_service as ds
    slip = _slip_by_number(ctx, number or "")
    if slip is None:
        return {"found": 0, "note": f"No gate pass {number} that you can see"}
    invs = ds.slip_invoices(ctx.db, slip)
    loads = list(ctx.db.scalars(select(Loading).where(Loading.slip_id == slip.id)))
    return {"found": 1, "dispatch_no": slip.dispatch_no, "date": slip.dispatch_date.isoformat() if slip.dispatch_date else None,
            "mode": slip.mode_label, "transporter": slip.transporter.name if slip.transporter else None,
            "auto": slip.outside_auto.name if slip.outside_auto else None, "vehicle": slip.vehicle_no,
            "cases": slip.total_cases, "invoices": slip.invoice_count, "freight": slip.freight_total,
            "auto_charge": slip.auto_charge, "charge": slip.total_charge, "paid": slip.amount_paid,
            "money_note": "charge = freight + auto_charge = the total of this gate pass",
            "payment": slip.payment_status, "void": slip.is_void,
            "gone_out": to_local(slip.gate_out_at).isoformat(timespec="minutes") if slip.gate_out_at else None,
            "loadings": [lo.number for lo in loads],
            "invoice_list": [{"invoice_no": i.invoice_no, "customer": i.customer.name,
                              "area": i.location.name if i.location else None, "cases": i.boxes, "state": i.status_label}
                             for i in invs][:40],
            "_sources": [{"label": f"Gate pass {slip.dispatch_no}", "url": f"/gatepass/{slip.id}"}]}


@register("get_loading",
          "Loads (vehicles being loaded): by load number (L-0030 or 30) or vehicle number; without either, all open "
          "loads. Shows each invoice's cartons loaded / total, short ones, and the gate pass if made.",
          {"type": "object", "properties": {"number": {"type": "string"}, "vehicle": {"type": "string"}}})
def get_loading(ctx: Context, number=None, vehicle=None):
    from app.services import loading_service as ls
    db = ctx.db
    cfa_ids = [c.id for c in visible_cfas(db, ctx.user, active_only=False)]
    stmt = select(Loading).where(Loading.cfa_id.in_(cfa_ids))
    if number:
        m = re.search(r"\d+", number)
        stmt = stmt.where(Loading.id == int(m.group(0))) if m else stmt.where(Loading.id == -1)
    elif vehicle:
        key = norm_vehicle(vehicle)
        stmt = stmt.where(Loading.vehicle_no.in_([v for (v,) in db.execute(select(Loading.vehicle_no).distinct())
                                                  if norm_vehicle(v) == key]))
    else:
        stmt = stmt.where(Loading.status == Loading.OPEN)
    los = list(db.scalars(stmt.order_by(Loading.id.desc()).limit(10)))
    out = []
    for lo in los:
        rows = ls.summary(db, lo)
        out.append({"loading": lo.number, "vehicle": lo.vehicle_no, "status": lo.status,
                    "started": to_local(lo.created_at).isoformat(timespec="minutes"), "by": lo.created_by.full_name,
                    "gatepass": lo.slip.dispatch_no if lo.slip else None,
                    "invoice_list": [{"invoice_no": r["invoice"].invoice_no, "customer": r["invoice"].customer.name,
                                      "loaded": r["scanned"], "total": r["total"], "complete": r["complete"],
                                      "short": r["short"]} for r in rows]})
    return {"found": len(out), "loadings": out,
            "_sources": [{"label": f"Loading {lo.number}", "url": f"/loadings/{lo.id}"} for lo in los]}


@register("tbb_due",
          "Money still to pay transporters / autos (TBB, to be billed) and cash paid at dispatch, by transporter - the "
          "dashboard's 'TBB left to pay'. Optional transporter and date range (dispatch date).",
          {"type": "object", "properties": {"transporter": {"type": "string"}, **DATE_PROPS}})
def tbb_due(ctx: Context, transporter=None, date_from=None, date_to=None):
    from app.services import dashboard
    from app.services.reports import Filters
    f = Filters(date_from=_d(date_from), date_to=_d(date_to))
    if transporter:
        tr, cands = _transporter(ctx, transporter)
        if tr is None:
            return _ask_back("transporter", cands, transporter)
        f.transporter_id = tr.id
    d = dashboard.freight_payments(ctx.db, ctx.user, f)
    return {"found": len(d["tbb_by_party"]), "tbb": d["tbb_due"], "count": d["tbb_slips"], "paid": d["cash_paid"],
            "items": [{"transporter": r["label"], "trips": r["slips"], "tbb": r["due"]} for r in d["tbb_by_party"]],
            "note": "tbb = still to pay; paid = cash paid at dispatch",
            "_sources": [{"label": "Dashboard", "url": "/"}]}


# ----------------------------------------------------------------------------- history: who did what, when
ACTION_WORDS = {
    "SLIP_GENERATED": "invoice put on gate pass", "GATEPASS_GENERATED": "gate pass made", "SLIP_PRINTED": "gate pass printed",
    "SLIP_REPRINTED": "gate pass reprinted", "GATEPASS_VOIDED": "gate pass voided", "SLIP_VOIDED": "gate pass voided",
    "GATEPASS_UNVOIDED": "gate pass put back", "GATE_OUT": "gone out (gate scan)", "GATE_OUT_BLOCKED": "gate scan refused",
    "DISPATCH_COMPLETED": "dispatched", "LABELS_PRINTED": "labels printed", "LABELS_REPRINTED": "labels reprinted",
    "LABELS_FAILED": "label print failed", "CASES_GENERATED": "carton labels made", "CASES_BOUND": "cartons tied to gate pass",
    "LOADING_STARTED": "loading started", "LOADING_MADE": "load made into a gate pass", "LOADING_CANCELLED": "loading cancelled",
    "LOADING_INVOICE_TAKEN_OFF": "invoice taken off the load", "LOADING_CARTON_REMOVED": "carton taken off the load",
    "LOADING_SHORT": "invoice let go short", "LOADING_MAKE_REFUSED": "make gate pass refused",
    "GATEPASS_REFUSED": "gate pass refused", "INVOICES_CLUBBED": "invoices clubbed", "INVOICES_UNCLUBBED": "invoices un-clubbed",
    "IMPORT_COMMITTED": "imported", "INVOICE_CORRECTED": "invoice corrected", "INVOICE_REMOVED": "invoice removed",
    "LR_ENTERED": "LR entered", "PAWATI_GENERATED": "Garage Pawati made", "PAWATI_PRINTED": "Garage Pawati printed",
    "PAWATI_REPRINTED": "Garage Pawati reprinted", "PAWATI_RECEIVED": "Garage Pawati received", "SIGNATURE_PHOTO": "signature photo",
    "OVERRIDE_REQUESTED": "change requested", "OVERRIDE_APPROVED": "change approved", "OVERRIDE_APPLIED": "change applied",
    "TRATE_PROPOSED": "rate proposed", "TRATE_APPROVED": "rate approved", "TRATE_VERSION_CLOSED": "old rate closed",
    "BOXES_ENTERED": "cases entered",
}


REFUSED = {"GATE_OUT_BLOCKED", "GATEPASS_REFUSED", "LOADING_MAKE_REFUSED"}


def _event(a: AuditLog, people: dict) -> dict:
    ev = {"time": to_local(a.ts).isoformat(timespec="seconds"),
          "what": ACTION_WORDS.get(a.action, a.action.lower().replace("_", " ")),
          "action": a.action, "by": people.get(a.username, a.username) if a.username != "system" else "system",
          "code": a.ref if a.record_type in ("DispatchSlip", "Loading", "Invoice") else None}
    if a.reason:                             # refusal message or the reason typed (void, reprint...); names become stand-ins
        ev["note"] = a.reason[:300]
    return ev


@register("record_history",
          "The full story of ONE record from the audit log - who did what and when: an invoice (number), a gate pass "
          "(number) or a load (L-number). Use it for 'kahan gaya', 'kisne kiya', 'kab hua'.",
          {"type": "object", "properties": {"invoice_no": {"type": "string"}, "gatepass": {"type": "string"},
                                            "loading": {"type": "string"}}})
def record_history(ctx: Context, invoice_no=None, gatepass=None, loading=None):
    db, people = ctx.db, _people(ctx.db)
    conds, src, title = [], [], None
    if invoice_no:
        inv = db.scalar(apply_invoice_scope(select(Invoice), ctx.user).where(Invoice.invoice_no == invoice_no.strip()))
        if inv is None:
            inv = db.scalar(apply_invoice_scope(select(Invoice), ctx.user).where(
                Invoice.invoice_no.ilike(f"%{invoice_no.strip()}%")).limit(1))
        if inv is None:
            if _slip_by_number(ctx, invoice_no) is not None:     # "00150" is usually a gate pass, said short
                return record_history(ctx, gatepass=invoice_no)
            return {"found": 0, "note": f"No invoice {invoice_no} that you can see"}
        title = f"Invoice {inv.invoice_no}"
        conds.append((AuditLog.record_type == "Invoice") & (AuditLog.record_id == str(inv.id)))
        if inv.dispatch_slip_id:
            conds.append((AuditLog.record_type == "DispatchSlip") & (AuditLog.record_id == str(inv.dispatch_slip_id)))
        loads = {c.loading_id or c.left_loading_id for c in db.scalars(select(DispatchCase).where(
            DispatchCase.invoice_id == inv.id)) if (c.loading_id or c.left_loading_id)}
        for lid in loads:
            conds.append((AuditLog.record_type == "Loading") & (AuditLog.record_id == str(lid)))
        conds.append(AuditLog.ref.like(f"%{inv.invoice_no}%"))
        if getattr(inv, "import_batch_id", None):          # its import is recorded once for the whole file
            conds.append((AuditLog.record_type == "ImportBatch") & (AuditLog.record_id == str(inv.import_batch_id)))
        src.append({"label": title, "url": f"/invoices/{inv.id}"})
    elif gatepass:
        slip = _slip_by_number(ctx, gatepass)
        if slip is None:
            return {"found": 0, "note": f"No gate pass {gatepass} that you can see"}
        title = f"Gate pass {slip.dispatch_no}"
        conds.append((AuditLog.record_type == "DispatchSlip") & (AuditLog.record_id == str(slip.id)))
        conds.append(AuditLog.ref == slip.dispatch_no)
        src.append({"label": title, "url": f"/gatepass/{slip.id}"})
    elif loading:
        m = re.search(r"\d+", loading)
        lo = db.get(Loading, int(m.group(0))) if m else None
        if lo is None or lo.cfa_id not in {c.id for c in visible_cfas(db, ctx.user, active_only=False)}:
            return {"found": 0, "note": f"No load {loading} that you can see"}
        title = f"Loading {lo.number}"
        conds.append((AuditLog.record_type == "Loading") & (AuditLog.record_id == str(lo.id)))
        src.append({"label": title, "url": f"/loadings/{lo.id}"})
    else:
        return {"found": 0, "note": "Say which invoice, gate pass or load"}
    rows = list(db.scalars(select(AuditLog).where(or_(*conds)).order_by(AuditLog.ts).limit(120)))
    events = [_event(a, people) for a in rows]
    if invoice_no and not any(e["action"] == "IMPORT_COMMITTED" for e in events) and getattr(inv, "imported_at", None):
        events.insert(0, {"time": to_local(inv.imported_at).isoformat(timespec="seconds"), "what": "imported",
                          "action": "IMPORTED", "by": None, "code": inv.invoice_no})
    return {"found": len(events), "label": title, "history": events, "_sources": src}


@register("recent_activity",
          "What happened in a time window (India time), e.g. Friday 19:20 to 20:00: gate passes, loads, labels, clubs, "
          "refusals - with who and when, only for records the person may see. Use it to investigate 'us din kya hua'. "
          "Window up to 2 days.",
          {"type": "object", "properties": {
              "start": {"type": "string", "description": "YYYY-MM-DDTHH:MM India time"},
              "end": {"type": "string", "description": "YYYY-MM-DDTHH:MM India time"},
              "person": {"type": "string", "description": "optional: only this user's actions"}},
           "required": ["start", "end"]}, min_level=MANAGER)
def recent_activity(ctx: Context, start=None, end=None, person=None):
    db, user, people = ctx.db, ctx.user, _people(ctx.db)
    a, b = _dt_local(start), _dt_local(end)
    if not a or not b or b <= a:
        return {"found": 0, "note": "Give a start and end like 2026-12-04T19:20"}
    b = min(b, a + timedelta(days=2))
    stmt = select(AuditLog).where(AuditLog.ts >= a, AuditLog.ts <= b, AuditLog.action.notin_(["LOGIN", "LOGOUT"]))
    if person:
        names = [u for u, full in people.items() if _words(person) in _words(full) or _words(person) in _words(u)]
        stmt = stmt.where(AuditLog.username.in_(names or ["-"]))
    cfas = {c.id for c in visible_cfas(db, user, active_only=False)}
    owner = level_of(user) == OWNER
    out = []
    for ev in db.scalars(stmt.order_by(AuditLog.ts).limit(400)):
        ok = owner
        if not ok and ev.record_type == "Invoice" and ev.record_id and ev.record_id.isdigit():
            inv = db.get(Invoice, int(ev.record_id))
            ok = bool(inv and can_see_invoice(user, inv))
        elif not ok and ev.record_type in ("DispatchSlip", "Loading") and ev.record_id and ev.record_id.isdigit():
            obj = db.get(DispatchSlip if ev.record_type == "DispatchSlip" else Loading, int(ev.record_id))
            ok = bool(obj and obj.cfa_id in cfas)
        if ok:
            out.append(_event(ev, people))
    return {"found": len(out), "date_from": to_local(a).isoformat(timespec="minutes"),
            "date_to": to_local(b).isoformat(timespec="minutes"), "history": out[:150],
            "note": "Only what CTDMS records; screens opened without saving are not in the history"}


SCAN_WORDS = {"INVALID": "not a CTDMS carton code", "TRAINING": "training label", "UNKNOWN": "unknown carton",
              "VOID": "void label", "NOT_LABEL_FIRST": "label not made at Labels to Print",
              "NOT_PRINTED": "label not printed yet", "ALREADY_OUT": "carton already gone out",
              "ON_GATEPASS": "carton already on a gate pass", "DUPLICATE": "scanned twice",
              "OTHER_LOADING": "carton belongs to another load", "OTHER_DEPOT": "carton of another depot",
              "IN_PLAN": "invoice is in a vehicle plan", "NOT_ON_LOADING": "carton not on this load",
              "WRONG_GATEPASS": "wrong gate pass scanned", "NOT_CLEARED": "gate pass not cleared to go out"}


@register("refusals",
          "Things CTDMS refused in a date range: carton scans refused at loading or at the gate (with the reason), "
          "gate scans refused, gate passes and 'make gate pass' refused. Use it for 'scan kyu nahi hua', "
          "'guard ne bola nahi ho raha'.",
          {"type": "object", "properties": {**DATE_PROPS, "invoice_no": {"type": "string"}}})
def refusals(ctx: Context, date_from=None, date_to=None, invoice_no=None):
    db, user = ctx.db, ctx.user
    today = ctx.today or date.today()
    b0 = _d(date_to)
    a = _d(date_from) or ((b0 - timedelta(days=30)) if b0 else today)   # only an end date: the 30 days before it
    b = b0 or a
    stmt = (select(CaseScan, DispatchCase, Invoice).join(DispatchCase, DispatchCase.id == CaseScan.case_id, isouter=True)
            .join(Invoice, Invoice.id == DispatchCase.invoice_id, isouter=True)
            .where(CaseScan.scanned_at >= _utc(a), CaseScan.scanned_at <= _utc(b, end=True),
                   CaseScan.result.notin_(["OK", "REMOVED", "GONE_OUT", "PAWATI_OK"])))
    if invoice_no:
        stmt = stmt.where(Invoice.invoice_no.ilike(f"%{invoice_no.strip()}%"))
    out = []
    for scan, case, inv in db.execute(stmt.order_by(CaseScan.scanned_at.desc()).limit(200)):
        if inv is not None and not can_see_invoice(user, inv):
            continue
        out.append({"time": to_local(scan.scanned_at).isoformat(timespec="seconds"),
                    "where": "gate" if (scan.station or "").startswith("gate") or scan.slip_id else (scan.station or "loading"),
                    "result": SCAN_WORDS.get(scan.result, scan.result.lower()), "code": scan.scanned_code[:20],
                    "invoice_no": inv.invoice_no if inv else None})
    people = _people(db)
    evs = list(db.scalars(select(AuditLog).where(
        AuditLog.ts >= _utc(a), AuditLog.ts <= _utc(b, end=True),
        AuditLog.action.in_(["GATE_OUT_BLOCKED", "GATEPASS_REFUSED", "LOADING_MAKE_REFUSED"])).order_by(AuditLog.ts.desc()).limit(100)))
    return {"found": len(out) + len(evs), "date_from": a.isoformat(), "date_to": b.isoformat(), "refusals": out[:80],
            "history": [_event(e, people) for e in evs],
            "note": "Refusals of 'make gate pass' and of the gate pass form are recorded from v1.10 on"}


# ----------------------------------------------------------------------------- exceptions (v1.11.0)
EXC_TYPES = {"scan_refused": "Carton scan refused", "dispatch_exception": "Dispatch exception (decided on the spot)",
             "invoice_exception": "Invoice problem", "gate_refused": "Gate pass / gate-out refused",
             "lr_missing": "Gone out, LR number missing"}
_OK_SCANS = ("OK", "GONE_OUT", "PAWATI_OK")
VEHICLE_IN_TEXT = re.compile(r"\b[A-Z]{2}\s*-?\s*\d{1,2}\s*-?\s*[A-Z]{0,3}\s*-?\s*\d{3,4}\b")   # CG04 MN 9750
_NOT_EXCEPTIONS = ("GARAGE_CHANGE", "INVOICE_FIX")        # record fixes kept in the same table, not exceptions


def _hm(dt: datetime, ref: datetime | None = None) -> str:
    """'16:32' (add the day when it is not the day of `ref`)."""
    return f"{dt:%H:%M}" if ref is None or dt.date() == ref.date() else f"{dt:%d %b %H:%M}"


@register("exceptions",
          "ONE tool for EVERY kind of exception / problem in a date range: carton scans refused, dispatch exceptions "
          "decided by the Depot Manager, invoice problems (no rate, boxes missing, area), gate pass / gate-out refused, "
          "gone out with the LR number still missing. Gives counts by type, person, hour and day, and the top cases with "
          "a link and what happened next. Prefer it over `refusals` for 'kitne exception aaye', 'exceptions kaise theek "
          "hue', 'before this were there any exceptions'. Dates default to today.",
          {"type": "object", "properties": {
              **DATE_PROPS,
              "kind": {"type": "string", "enum": list(EXC_TYPES), "description":
                       "only this type. dispatch_exception = URGENT single trips (and their reasons), carton count "
                       "differs, transporter not allowed, short load, gate exception. gate_refused = CTDMS refused to make "
                       "/ let out a gate pass. scan_refused = a carton scan was refused. invoice_exception = no rate, "
                       "boxes missing, area. lr_missing = gone out without LR."},
              "invoice_no": {"type": "string"},
              "only_open": {"type": "boolean", "description": "list only cases with no fix found yet"}}})
def exceptions(ctx: Context, date_from=None, date_to=None, kind=None, invoice_no=None, only_open=False):
    db, user = ctx.db, ctx.user
    today = ctx.today or date.today()
    b0 = _d(date_to)
    a = _d(date_from) or ((b0 - timedelta(days=30)) if b0 else today)   # 'before this' gives only an end date
    b = b0 or a
    if b < a:
        a, b = b, a
    if kind and kind not in EXC_TYPES:
        return {"found": 0, "note": "kind must be one of: " + ", ".join(EXC_TYPES)}
    lo, hi = _utc(a), _utc(b, end=True)
    want = lambda k: not kind or kind == k                       # noqa: E731
    names = {u.id: u.username for u in db.scalars(select(User))}
    cfas = {c.id for c in visible_cfas(db, user, active_only=False)}
    owner = level_of(user) == OWNER
    no = invoice_no.strip() if invoice_no else None
    slips: dict = {}

    def slip(i):
        if i not in slips:
            slips[i] = db.get(DispatchSlip, i) if i else None
        return slips[i]

    cases: list[dict] = []
    capped = False

    def add(t_local, typ, label, who, inv, sl, why, nxt, open_, url, code=None):
        cases.append({"t": t_local, "kind": typ, "label": label, "by": who, "invoice_no": inv.invoice_no if inv else None,
                      "dispatch_no": sl.dispatch_no if sl else None, "why": (why or "")[:80], "next": nxt, "open": open_,
                      "url": url, "code": code})

    # 1. carton scans refused (+ a later OK scan of the same code)
    if want("scan_refused"):
        stmt = (select(CaseScan, Invoice).join(DispatchCase, DispatchCase.id == CaseScan.case_id, isouter=True)
                .join(Invoice, Invoice.id == DispatchCase.invoice_id, isouter=True)
                .where(CaseScan.scanned_at >= lo, CaseScan.scanned_at <= hi, CaseScan.result.notin_(["OK", "REMOVED", "GONE_OUT", "PAWATI_OK"])))
        if no:
            stmt = stmt.where(Invoice.invoice_no.ilike(f"%{no}%"))
        rows = list(db.execute(stmt.order_by(CaseScan.scanned_at.desc()).limit(200)))
        capped = capped or len(rows) == 200
        oks: dict = {}
        codes = {s.scanned_code for s, _ in rows}
        if codes:
            for code, at, uid in db.execute(select(CaseScan.scanned_code, CaseScan.scanned_at, CaseScan.scanned_by_id).where(
                    CaseScan.scanned_code.in_(codes), CaseScan.result.in_(_OK_SCANS), CaseScan.scanned_at >= lo)
                    .order_by(CaseScan.scanned_at).limit(1000)):
                oks.setdefault(code, []).append((at, uid))
        for s, inv in rows:
            sl = slip(s.slip_id)
            if inv is not None and not can_see_invoice(user, inv):
                continue
            if inv is None and sl is not None and not owner and sl.cfa_id not in cfas:
                continue
            where = "gate" if (s.station or "").startswith("gate") or s.slip_id else (s.station or "loading")
            t = to_local(s.scanned_at)
            later = next(((at, uid) for at, uid in oks.get(s.scanned_code, []) if at > s.scanned_at), None)
            nxt = (f"scanned OK at {_hm(to_local(later[0]), t)} by {names.get(later[1], 'someone')}" if later
                   else "not fixed yet")
            add(t, "scan_refused", EXC_TYPES["scan_refused"], names.get(s.scanned_by_id), inv, sl,
                f"{SCAN_WORDS.get(s.result, s.result.lower())} (at {where})", nxt, later is None,
                f"/invoices/{inv.id}" if inv else (f"/gatepass/{sl.id}" if sl else "/gatepass/gate"))

    # 2. dispatch exceptions decided by the Depot Manager
    if want("dispatch_exception"):
        stmt = (select(DispatchException, Invoice).join(Invoice, Invoice.id == DispatchException.invoice_id, isouter=True)
                .where(DispatchException.created_at >= lo, DispatchException.created_at <= hi,
                       DispatchException.kind.notin_(_NOT_EXCEPTIONS)))
        if no:
            stmt = stmt.where(Invoice.invoice_no.ilike(f"%{no}%"))
        rows = list(db.execute(stmt.order_by(DispatchException.created_at.desc()).limit(200)))
        capped = capped or len(rows) == 200
        for ex, inv in rows:
            sl = slip(ex.slip_id)
            if inv is not None and not can_see_invoice(user, inv):
                continue
            if inv is None and not owner and not (sl is not None and sl.cfa_id in cfas):
                continue
            who = names.get(ex.user_id)
            if sl is not None and sl.gate_out_at:
                nxt, open_ = f"decided by {who or 'depot manager'}; gate pass gone out at {_hm(to_local(sl.gate_out_at), to_local(ex.created_at))}", False
            elif sl is not None and not sl.is_void:
                nxt, open_ = f"decided by {who or 'depot manager'}; gate pass not gone out yet", True
            else:
                nxt, open_ = f"decided by {who or 'depot manager'}", False
            label = ex.label
            if ex.kind == "URGENT_TRIP" and VEHICLE_IN_TEXT.search((ex.reason or "").upper()):
                label += " - MISTAKE: a vehicle number was typed in the urgent-reason box (it belongs in Vehicle no)"
            add(to_local(ex.created_at), "dispatch_exception", label, who, inv, sl, ex.reason, nxt, open_,
                f"/gatepass/{sl.id}" if sl else (f"/invoices/{inv.id}" if inv else "/gatepass"))

    # 3. invoices that carry an exception code (open while the code is set)
    if want("invoice_exception"):
        at = func.coalesce(Invoice.imported_at, Invoice.created_at)
        stmt = apply_invoice_scope(select(Invoice), user).where(
            Invoice.exception_code.isnot(None), Invoice.status != S.CANCELLED, at >= lo, at <= hi)
        if no:
            stmt = stmt.where(Invoice.invoice_no.ilike(f"%{no}%"))
        invs = list(db.scalars(stmt.order_by(at.desc()).limit(200)))
        capped = capped or len(invs) == 200
        for inv in invs:
            label = ExceptionCode.LABELS.get(inv.exception_code, inv.exception_code)
            add(to_local(inv.imported_at or inv.created_at), "invoice_exception", label, names.get(inv.imported_by_id), inv,
                slip(inv.dispatch_slip_id), inv.exception_reason or label, "still open", True, f"/invoices/{inv.id}",
                inv.exception_code)

    # 4. gate pass / gate-out / make-gate-pass refused (+ the slip gone out afterwards)
    if want("gate_refused") and not no:
        evs = list(db.scalars(select(AuditLog).where(AuditLog.ts >= lo, AuditLog.ts <= hi, AuditLog.action.in_(sorted(REFUSED)))
                              .order_by(AuditLog.ts.desc()).limit(150)))
        capped = capped or len(evs) == 150
        for e in evs:
            rid = int(e.record_id) if (e.record_id or "").isdigit() else None
            sl = slip(rid) if e.record_type == "DispatchSlip" else None
            lod = db.get(Loading, rid) if (e.record_type == "Loading" and rid) else None
            obj = sl or lod
            if not owner and not (obj.cfa_id in cfas if obj is not None else e.user_id == user.id):
                continue
            t = to_local(e.ts)
            nxt, open_ = "not fixed yet", True
            if sl is not None and sl.gate_out_at and sl.gate_out_at >= e.ts:
                nxt, open_ = f"gone out at {_hm(to_local(sl.gate_out_at), t)} by {names.get(sl.gate_out_by_id, 'gate staff')}", False
            elif sl is not None and sl.is_void:
                nxt, open_ = "gate pass voided", False
            elif lod is not None and lod.slip_id:
                made = slip(lod.slip_id)
                nxt, open_ = f"gate pass {made.dispatch_no} made" if made else "gate pass made", False
            add(t, "gate_refused", ACTION_WORDS.get(e.action, e.action.lower()), e.username if e.username != "system" else None,
                None, sl or (slip(lod.slip_id) if lod is not None and lod.slip_id else None), e.reason or "", nxt, open_,
                f"/gatepass/{sl.id}" if sl else (f"/loadings/{lod.id}" if lod else "/gatepass"))

    # 5. gone out and still no LR number (transporters marked "No LR" are left out, as in LR pending)
    if want("lr_missing"):
        stmt = apply_invoice_scope(select(Invoice), user).where(
            Invoice.status == S.DISPATCHED, Invoice.dispatch_date >= a, Invoice.dispatch_date <= b, Invoice.lr_no.is_(None),
            Invoice.transporter_id.isnot(None),
            Invoice.transporter_id.notin_(select(Transporter.id).where(Transporter.no_lr.is_(True))))
        if no:
            stmt = stmt.where(Invoice.invoice_no.ilike(f"%{no}%"))
        invs = list(db.scalars(stmt.order_by(Invoice.dispatch_date.desc(), Invoice.id.desc()).limit(200)))
        capped = capped or len(invs) == 200
        for inv in invs:
            days = max(0, (today - inv.dispatch_date).days)
            add(datetime.combine(inv.dispatch_date, inv.dispatch_time or time(0, 0)), "lr_missing", EXC_TYPES["lr_missing"],
                names.get(inv.completed_by_id), inv, slip(inv.dispatch_slip_id), "LR number not entered",
                f"LR still missing ({days} day{'s' if days != 1 else ''})", True, f"/invoices/{inv.id}")

    cases.sort(key=lambda c: c["t"], reverse=True)
    by_type: dict = {}
    by_person: dict = {}
    by_hour: dict = {}
    by_day: dict = {}
    for c in cases:
        by_type[c["kind"]] = by_type.get(c["kind"], 0) + 1
        if c["by"]:
            by_person[c["by"]] = by_person.get(c["by"], 0) + 1
        h = f"{c['t'].hour:02d}"
        by_hour[h] = by_hour.get(h, 0) + 1
        d = c["t"].date().isoformat()
        by_day[d] = by_day.get(d, 0) + 1
    shown = [c for c in cases if c["open"]] if only_open else cases
    top = [{"kind": c["kind"], "label": c["label"], "time": c["t"].isoformat(timespec="seconds"), "by": c["by"],
            "invoice_no": c["invoice_no"], "dispatch_no": c["dispatch_no"], "why": c["why"], "next": c["next"],
            "url": c["url"], "open": c["open"], **({"code": c["code"]} if c["code"] else {})}
           for c in shown[:15]]
    # Field names are the ones privacy.py lets through (by_type / by_person / still_open... would be dropped):
    # groups = by type, summary = by person (top 8), rows = by hour, history = by day, pending = still open, items = top cases
    out = {"found": len(cases), "total": len(cases), "date_from": a.isoformat(), "date_to": b.isoformat(),
           "groups": [{"kind": k, "label": EXC_TYPES[k], "count": n} for k, n in sorted(by_type.items(), key=lambda x: -x[1])],
           "summary": [{"by": k, "count": n} for k, n in sorted(by_person.items(), key=lambda x: -x[1])[:8]],
           "rows": [{"time": h, "count": by_hour[h]} for h in sorted(by_hour)],
           "history": [{"day": d, "count": by_day[d]} for d in sorted(by_day)],
           "pending": sum(1 for c in cases if c["open"]), "items": top,
           "_sources": [{"label": f"{c['label']}: {c['invoice_no'] or c['dispatch_no'] or ''}".strip(" :"), "url": c["url"]}
                        for c in shown[:15]]}
    if capped:
        out["note"] = "Very many cases: counts cover the newest ones only"
    return out


# ----------------------------------------------------------------------------- the screen: light up the next steps
def _record_url(ctx, url: str) -> str:
    """Links written with a record's number ('/loadings/L-0001', '/gatepass/DS/RPR/2627/00016') -> the real page."""
    m = re.fullmatch(r"/loadings/L-?0*(\d+)(/.*)?", url, re.I)
    if m:
        return f"/loadings/{m.group(1)}{m.group(2) or ''}"
    m = re.fullmatch(r"/gatepass/((?:DS/)?[A-Z]+/\d{4}/\d+)", url, re.I)
    if m:
        slip = _slip_by_number(ctx, m.group(1))
        return f"/gatepass/{slip.id}" if slip is not None else ""
    return url


def _menu_url(user, words: str) -> str:
    """The link of the menu a step names ('Dispatch desk › Loading', 'Loading screen par jaiye'), if it names one."""
    from app.web.templating import nav_for
    w = (words or "").lower()
    best = ""
    for _g, items in nav_for(user):
        for label, u, _i in items:
            name = label.lower().split("· ")[-1].strip()
            if len(name) >= 4 and re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", w) and len(name) > len(best):
                best, url = name, u
    return url if best else ""


def _may_open(user, url: str) -> bool:
    """The url is one of this person's menus (or a page under one, e.g. /gatepass/12 under /gatepass)."""
    from app.web.templating import nav_for
    path = url.split("?", 1)[0].rstrip("/") or "/"
    for _g, items in nav_for(user):
        for _label, u, _i in items:
            u = u.rstrip("/") or "/"
            if path == u or (u != "/" and path.startswith(u + "/")):
                return True
    return False


@register("show_steps",
          "Light up, in yellow on the person's screen, where to click / choose / type, as numbered steps. Each step: "
          "text (short, the person's language) and EITHER target = an id from the screen report (fields / buttons / "
          "grey_buttons ids like e12) OR target_text = the visible label or button text (e.g. 'Local auto'), and "
          "optionally url = a CTDMS screen to open first (e.g. /loadings) when the place is on another screen.",
          {"type": "object", "properties": {
              "steps": {"type": "array", "items": {"type": "object", "properties": {
                  "text": {"type": "string"}, "target": {"type": "string"}, "target_text": {"type": "string"},
                  "url": {"type": "string"}}, "required": ["text"]}},
              "why": {"type": "string", "description": "one line: what was wrong"},
              "goal": {"type": "string", "description": "the whole job these steps finish, e.g. 'Gate pass for CG04JC8381' "
                                                        "(shown pinned while the person moves across screens)"},
              "tip": {"type": "string", "description": "one short learning tip shown when the job is done: the menu "
                                                       "path or shortcut key to do it alone next time"}},
           "required": ["steps"]}, ui=True)
def show_steps(ctx: Context, steps=None, why=None, goal=None, tip=None):
    ids = set()
    for sect in ("fields", "buttons", "grey_buttons", "links"):
        ids |= {str(x.get("id")) for x in (ctx.screen.get(sect) or []) if isinstance(x, dict) and x.get("id")}
    clean = []
    for s in (steps or [])[:8]:
        if not isinstance(s, dict) or not s.get("text"):
            continue
        step = {"text": re.sub(r"\s*\(\s*[a-z]+(?:_[a-z]+)+\s*\)", "", str(s["text"]))[:200]}   # no field names (outside_auto_id)
        if s.get("target") and str(s["target"]) in ids:            # only boxes that really are on this screen
            step["target"] = str(s["target"])
        if s.get("target_text"):
            step["target_text"] = str(s["target_text"])[:80]
        url = _record_url(ctx, str(s.get("url") or ""))
        if url and re.fullmatch(r"(L-\d+|DS/[\w/]+|\d{3,6})", str(s.get("target_text") or "").strip()):
            step.pop("target_text", None)                       # "open L-0001" with its link: a "go there" step
        if not url and not step.get("target"):                  # "open Loading" with no link: the menu's own link
            url = _menu_url(ctx.user, s.get("target_text") or s.get("text") or "")
        if url and not step.get("target") and _menu_url(ctx.user, s.get("target_text") or s.get("text") or "") == url.split("?")[0]:
            step.pop("target_text", None)                       # it names that menu: a "go there" step, nothing to light
        if url.startswith("/") and not url.startswith("//") and _may_open(ctx.user, url):   # only screens they can open
            step["url"] = url[:200]
        clean.append(step)
    if clean and (goal or tip):                 # the job and its tip ride on the first step
        clean[0]["goal"] = str(goal or "")[:120]
        clean[0]["tip"] = str(tip or "")[:200]
    return {"shown": len(clean), "why": why, "_steps": clean}


@register("offer_choices",
          "Show 2-4 tap-able choices under your answer when the person's next move is a choice (e.g. after "
          "whats_on_now, or one question back). Each: label (short, their language) and ask = the WHOLE request in "
          "their words, sent for them when they tap it (e.g. 'Open loads complete karke gate pass banana hai - "
          "step by step guide karo'), never one word.",
          {"type": "object", "properties": {"choices": {"type": "array", "items": {"type": "object", "properties": {
              "label": {"type": "string"}, "ask": {"type": "string"}}, "required": ["label"]}}},
           "required": ["choices"]}, ui=True)
def offer_choices(ctx: Context, choices=None):
    out = [{"label": str(c["label"])[:60], "ask": str(c.get("ask") or c["label"])[:300]}
           for c in (choices or [])[:4] if isinstance(c, dict) and c.get("label")]
    return {"shown": len(out), "_choices": out}


@register("remember_fact",
          "Suggest a business fact worth remembering for next time (e.g. 'Y Medicals is the same customer as "
          "CUSTOMER_4', 'Principal X changes rates every April'). Nothing is saved until the person confirms it.",
          {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}, trust="suggest")
def remember_fact(ctx: Context, fact=None):
    fact = (fact or "").strip()[:300]
    return {"pending": bool(fact), "note": "asked the person to confirm", "_fact": fact or None}


# ----------------------------------------------------------------------------- "ab kya karu": the day's work, now
PHASES = ((11, "start of the day"), (17, "during the day"), (24, "end of the day"))


@register("whats_on_now",
          "The work waiting right now in the person's depots, with the time of day: invoices without labels, labels "
          "not confirmed, open loads (who, vehicle, cartons, since when), gate passes not gone out, gone out without "
          "LR, exceptions / missing rates, deliveries pending, approvals waiting for this person - plus suggested next "
          "jobs in order for this time of day (only screens this person can open). Counts and names only, no money. "
          "Use it for 'ab kya karu', 'what next', 'kya baaki hai', or a vague question on a screen with nothing wrong.",
          {"type": "object", "properties": {}})
def whats_on_now(ctx: Context):
    from app.services.dashboard import ops_dashboard_data
    from app.services.utils import local_now
    from app.models import InvoiceOverride
    from app.models.invoice import OverrideStatus
    db, user = ctx.db, ctx.user
    now = getattr(ctx, "now", None) or local_now()
    phase = next(p for h, p in PHASES if now.hour < h)
    k = ops_dashboard_data(db, user)["kpi"]
    scoped = lambda stmt: apply_invoice_scope(stmt, user)  # noqa: E731
    no_labels = int(db.scalar(select(func.count()).select_from(scoped(select(Invoice.id).where(
        Invoice.status.in_([S.PENDING, S.VERIFIED]),
        ~select(DispatchCase.id).where(DispatchCase.invoice_id == Invoice.id,
                                       DispatchCase.status != CaseStatus.VOID).exists())).subquery())) or 0)
    not_confirmed = int(db.scalar(select(func.count()).select_from(scoped(
        select(DispatchCase.id).join(Invoice, DispatchCase.invoice_id == Invoice.id)
        .where(DispatchCase.status == CaseStatus.LABEL_PENDING)).subquery())) or 0)
    cfa_ids = [c.id for c in visible_cfas(db, user, active_only=False)]
    people = _people(db)
    loads = []
    for lo in db.scalars(select(Loading).where(Loading.cfa_id.in_(cfa_ids), Loading.status == Loading.OPEN)
                         .order_by(Loading.id).limit(8)):
        n = db.scalar(select(func.count()).where(DispatchCase.loading_id == lo.id)) or 0
        loads.append({"load": lo.number, "vehicle": lo.vehicle_no, "cartons": int(n),
                      "started_by": lo.created_by.full_name if lo.created_by else None,
                      "since": to_local(lo.created_at).isoformat(timespec="minutes")})
    waiting_gate = [{"gatepass": s.dispatch_no, "vehicle": s.vehicle_no,
                     "made": to_local(s.generated_at).isoformat(timespec="minutes") if s.generated_at else None}
                    for s in db.scalars(apply_slip_scope(select(DispatchSlip), user).where(
                        DispatchSlip.is_void.is_(False), DispatchSlip.gate_out_at.is_(None))
                        .order_by(DispatchSlip.id).limit(6))]
    approvals = 0
    if user.can("override.approve"):
        approvals += int(db.scalar(select(func.count()).select_from(scoped(
            select(InvoiceOverride.id).join(Invoice, InvoiceOverride.invoice_id == Invoice.id)
            .where(InvoiceOverride.status == OverrideStatus.PENDING)).subquery())) or 0)
    if user.can("rate.approve"):
        approvals += int(db.scalar(select(func.count()).where(TransporterRate.status == RateStatus.PENDING_APPROVAL)) or 0)
    work = {"invoices_without_labels": no_labels, "labels_not_confirmed": not_confirmed, "open_loads": loads,
            "gatepasses_not_gone_out": {"count": k["at_gate"], "oldest": waiting_gate},
            "gone_out_without_lr": k["lr_pending"], "exceptions": k["exceptions"], "rate_missing": k["rate_missing"],
            "deliveries_pending": k["deliveries_pending"], "dispatched_today": k["dispatched_today"],
            "approvals_waiting_for_you": approvals}
    # the jobs, in the order that makes sense for this time of the day
    jobs = {"labels": (no_labels + not_confirmed, "Print / confirm case labels", "/labels-desk"),
            "loads": (len(loads), "Finish the open loads and make their gate pass", "/loadings"),
            "gate": (k["at_gate"], "Gate passes made but not gone out", "/gatepass"),
            "exceptions": (k["exceptions"] + k["rate_missing"], "Resolve exceptions / missing rates", "/exceptions"),
            "lr": (k["lr_pending"], "Enter LR numbers", "/gatepass/lr-pending"),
            "approvals": (approvals, "Approvals waiting for you", "/approvals"),
            "deliveries": (k["deliveries_pending"], "Record deliveries", "/deliveries"),
            "import": (1, "Import today's invoices from the ERP", "/imports")}
    order = {"start of the day": ["loads", "gate", "import", "labels", "approvals", "exceptions", "lr", "deliveries"],
             "during the day": ["loads", "labels", "gate", "exceptions", "approvals", "lr", "import", "deliveries"],
             "end of the day": ["exceptions", "gate", "loads", "lr", "approvals", "deliveries", "labels"]}[phase]
    suggest = [{"job": jobs[j][1], "count": jobs[j][0] if j != "import" else None, "url": jobs[j][2]}
               for j in order if jobs[j][0] and _may_open(user, jobs[j][2])][:4]
    return {"now": now.strftime("%A %H:%M"), "part_of_day": phase, "work": work, "suggested_next": suggest,
            "_sources": [{"label": "Dashboard", "url": "/"}]}


# ----------------------------------------------------------------------------- v1.10.2: prepare for approval
def _prepared(res: dict, ctx: Context) -> dict:
    """What the AI gets back (masked like every tool result) and, under _proposal, the card for the panel."""
    from app.osai import proposals as pr
    if not res.get("prepared"):
        return {"prepared": False, "problems": res.get("problems", []), "warnings": res.get("warnings", []),
                "note": "nothing was prepared - ask the person for what is missing"}
    p = res["proposal"]
    return {"prepared": True, "proposal_id": p.id, "warnings": p.warnings or [],
            "next": "The person checks the card under your answer, types the mobile (new transporter) and presses "
                    "'Approval ke liye bhejo'; then someone with approval rights approves it in Approvals.",
            "_proposal": pr.card(p)}


@register("prepare_transporter",
          "Prepare a NEW transporter with its rate card for approval (the person asked to add one). Give its name, "
          "cash or TBB, and each delivery area with its rate per case, and the date the rates start (YYYY-MM-DD, today "
          "or later). Never pass a mobile number - the person types it on the card. Nothing is created: CTDMS makes a "
          "draft card that the person checks and sends to Approvals. If something is missing, ask for it.",
          {"type": "object", "properties": {
              "name": {"type": "string"}, "payment": {"type": "string", "enum": ["CASH", "TBB"]},
              "areas": {"type": "array", "items": {"type": "object", "properties": {
                  "area": {"type": "string"}, "rate_per_case": {"type": "string"}}, "required": ["area"]}},
              "effective_from": {"type": "string"}}, "required": ["name"]},
          min_level=MANAGER, trust="approve", writes=True)
def prepare_transporter(ctx: Context, name=None, payment=None, areas=None, effective_from=None):
    from app.osai import proposals as pr
    res = pr.prepare_new_transporter(ctx.db, ctx.user, name=name or "", payment=payment or "", areas=areas or [],
                                     effective_from=effective_from, today=ctx.today or date.today(),
                                     pick_area=lambda t: _area(ctx, t))
    return _prepared(res, ctx)


@register("prepare_rate",
          "Prepare a rate change (or a first rate) for an EXISTING transporter and one delivery area, for approval: "
          "transporter, area, the new rate per case and the date it starts (YYYY-MM-DD, today or later). Nothing is "
          "changed: CTDMS makes a draft card that the person checks and sends to Approvals. It warns when the rate is "
          "far from the current one (e.g. 1800 for 18).",
          {"type": "object", "properties": {
              "transporter": {"type": "string"}, "area": {"type": "string"}, "rate_per_case": {"type": "string"},
              "effective_from": {"type": "string"}}, "required": ["transporter", "area", "rate_per_case"]},
          min_level=MANAGER, trust="approve", writes=True)
def prepare_rate(ctx: Context, transporter=None, area=None, rate_per_case=None, effective_from=None):
    from app.osai import proposals as pr
    t, tc = _transporter(ctx, transporter or "")
    if t is None:
        return _ask_back("transporter", tc, transporter or "")
    a, ac = _area(ctx, area or "")
    if a is None:
        return _ask_back("area", ac, area or "")
    res = pr.prepare_rate(ctx.db, ctx.user, transporter=t, area=a, rate=rate_per_case, effective_from=effective_from,
                          today=ctx.today or date.today())
    return _prepared(res, ctx)


@register("prepare_invoice_fix",
          "Prepare a fix for invoices entered under the WRONG CUSTOMER, for approval (e.g. 'Tulsyan Agencies ko Tulsyan "
          "X mein modify karna hai, invoice 545 546 547 date 10/12/26'). Give the invoice numbers as typed (a part like "
          "545 is fine), the date (YYYY-MM-DD; Indian 10/12/26 = 10 December 2026), the customer they are under now "
          "(from_customer) and the right customer (to_customer), names in English letters. It finds the invoices, "
          "checks the right customer exists, and finds the same numbers typed again as other invoices. "
          "cancel_duplicates only if the person said yes to cancelling those. If it returns problems or choices, ask "
          "the person (offer_choices) - never guess a customer.",
          {"type": "object", "properties": {
              "invoice_numbers": {"type": "array", "items": {"type": "string"}},
              "invoice_date": {"type": "string"}, "from_customer": {"type": "string"},
              "to_customer": {"type": "string"}, "reason": {"type": "string"},
              "cancel_duplicates": {"type": "boolean"}}, "required": ["invoice_numbers", "to_customer"]},
          min_level=MANAGER, trust="approve", writes=True)
def prepare_invoice_fix(ctx: Context, invoice_numbers=None, invoice_date=None, from_customer=None, to_customer=None,
                        reason=None, cancel_duplicates=False):
    from app.osai import proposals as pr
    res = pr.prepare_invoice_fix(ctx.db, ctx.user, numbers=invoice_numbers or [], on=invoice_date,
                                 from_customer=from_customer, to_customer=to_customer,
                                 cancel_duplicates=bool(cancel_duplicates), reason=reason or "Wrong customer",
                                 today=ctx.today or date.today(), pick_customer=lambda t: _cust(ctx, t),
                                 scope=lambda stmt: apply_invoice_scope(stmt, ctx.user))
    out = _prepared(res, ctx)
    if not res.get("prepared") and res.get("ask"):
        out["choices_for_person"] = res["ask"]           # names go out as stand-ins (allow-list)
    if res.get("prepared"):
        out["duplicates_found"] = res.get("duplicates_found", 0)
    return out
