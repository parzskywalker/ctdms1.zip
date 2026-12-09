"""v1.10.2: what the OSAI Helper PREPARES for a person to approve - a new transporter with its rate card, or a rate
change for an existing transporter.

The AI only fills a draft (osai_proposals, status DRAFT); nothing touches the masters. The person checks the card in
the panel, types the mobile himself (it never goes to the AI) and presses "Approval ke liye bhejo" (SUBMITTED) - a
plain button, so text on a screen or in a customer name can never push a draft forward. A person with ai.approve
approves it on the Approvals screen; only then CTDMS creates the transporter and the rates through the same
services the rate-card screen uses (the rate checks run again at that moment), all in one transaction, audited.

Scope (owner, 10 Dec 2026): a Depot Manager's draft is for his own depot - the transporter serves only his depot and
each rate is a depot rate. The Depot Manager may approve his own drafts (ai.approve); every self-approval is audited
as such. rate.allow_self_approval is NOT used, so maker-checker on the rate-card screen stays as it was.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CFA, Location, Transporter, TransporterRate, User
from app.models.base import utcnow
from app.models.freight import RateStatus
from app.models.osai import OsaiProposal
from app.services import audit
from app.services import transporter_rate_service as trs
from app.services.errors import BusinessError
from app.services.master_codes import next_code
from app.services.scope import visible_cfas

MODULE = "OSAI"
FAR_OFF = Decimal("0.25")        # more than 25% away from the usual / current rate -> a warning on the card


def parse_rate(value) -> Decimal | None:
    """'35', 'Rs 35', '₹35.50', '35 rupay case' -> Decimal; None when there is no number."""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(value or ""))
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def parse_date(value, today: date) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else today
    except ValueError:
        return None


def depot_of(user: User) -> int | None:
    """The depot a draft is for: the person's own depot; None (every depot) only for an all-depot login."""
    if user.all_cfas:
        return None
    ids = [c.id for c in user.cfas]
    return ids[0] if ids else None


def usual_rate(db: Session, location_id: int, on: date) -> Decimal | None:
    """The average approved rate per case to this area today, over all transporters (to spot a typo like 1800)."""
    rows = [r.rate_per_case for r in db.scalars(select(TransporterRate).where(
        TransporterRate.location_id == location_id, TransporterRate.status == RateStatus.APPROVED,
        TransporterRate.effective_from <= on,
        (TransporterRate.effective_to.is_(None)) | (TransporterRate.effective_to >= on)))]
    return (sum(rows) / len(rows)).quantize(Decimal("0.01")) if rows else None


def _far(new: Decimal, base: Decimal | None) -> bool:
    return bool(base) and abs(new - base) > base * FAR_OFF


def similar_transporters(db: Session, name: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if len(w) > 2 and w not in
             {"transport", "transports", "roadlines", "roadways", "logistics", "carrier", "carriers", "cargo",
              "movers", "goods", "express", "service", "services", "the", "and", "shree", "shri", "sri", "jai", "new",
              "maa", "om", "sai"}]
    out = []
    for t in db.scalars(select(Transporter)):
        tn = t.name.lower()
        if tn == (name or "").strip().lower() or (words and any(w in tn for w in words)):
            out.append(t.name)
    return out[:5]


# ----------------------------------------------------------------------------- the AI prepares (DRAFT)
def _area_rows(db: Session, areas: list, today: date, frm: date, pick_area) -> tuple[list, list, list]:
    """[{area, rate}] -> rows to save, warnings, problems (problems stop the draft)."""
    rows, warns, problems = [], [], []
    for a in (areas or [])[:20]:
        if not isinstance(a, dict):
            continue
        loc, cands = pick_area(a.get("area") or "")
        rate = parse_rate(a.get("rate_per_case") if a.get("rate_per_case") is not None else a.get("rate"))
        if loc is None:
            problems.append(f"Area '{a.get('area')}' is not in CTDMS" + (f" (did you mean {', '.join(c.name for c in cands)}?)"
                                                                         if cands else ""))
            continue
        if rate is None or rate <= 0:
            problems.append(f"No rate per case for {loc.name}")
            continue
        if rate > Decimal("10000"):
            problems.append(f"Rate ₹{rate} per case for {loc.name} looks unrealistic")
            continue
        usual = usual_rate(db, loc.id, today)
        if _far(rate, usual):
            hint = f" Did you mean ₹{(rate / 100).quantize(Decimal('0.01'))}?" if usual and rate >= usual * 10 else ""
            warns.append(f"{loc.name}: ₹{rate} per case is far from the usual ₹{usual} for this area.{hint}")
        rows.append({"location_id": loc.id, "area": loc.name, "rate": str(rate), "effective_from": frm.isoformat()})
    return rows, warns, problems


def prepare_new_transporter(db: Session, user: User, *, name: str, payment: str, areas: list, effective_from,
                            today: date, pick_area, action_id: int | None = None) -> dict:
    name = re.sub(r"\s+", " ", (name or "").strip())[:150]
    if len(name) < 3:
        return {"prepared": False, "problems": ["The transporter's name is missing"]}
    pay = "CASH" if "cash" in (payment or "").lower() else "TBB" if "tbb" in (payment or "").lower() or "bill" in (payment or "").lower() else None
    frm = parse_date(effective_from, today)
    problems = []
    if pay is None:
        problems.append("Cash or TBB? (paid at dispatch, or billed later)")
    if frm is None or frm < today:
        problems.append("The rate can start today or later (give the date)")
        frm = frm or today
    rows, warns, more = _area_rows(db, areas, today, frm, pick_area)
    problems += more
    if not rows and not more:
        problems.append("At least one delivery area with its rate per case")
    same = similar_transporters(db, name)
    if any(s.lower() == name.lower() for s in same):
        problems.append(f"{name} is already in CTDMS - prepare a rate for it instead")
    elif same:
        warns.append("Similar names already in CTDMS: " + ", ".join(same) + " - is it one of these?")
    if problems:
        return {"prepared": False, "problems": problems, "warnings": warns}
    p = OsaiProposal(created_by_id=user.id, cfa_id=depot_of(user), kind=OsaiProposal.NEW_TRANSPORTER,
                     status=OsaiProposal.DRAFT, data={"name": name, "payment_mode": pay, "rates": rows},
                     warnings=warns, action_id=action_id)
    db.add(p)
    db.flush()
    return {"prepared": True, "proposal": p}


def prepare_rate(db: Session, user: User, *, transporter: Transporter, area: Location, rate, effective_from,
                 today: date, action_id: int | None = None) -> dict:
    value = parse_rate(rate)
    frm = parse_date(effective_from, today)
    problems, warns = [], []
    if value is None or value <= 0:
        problems.append("The new rate per case is missing")
    if frm is None or frm < today:
        problems.append("A rate change can start today or later (give the date)")
    cfa_id = depot_of(user)
    if not problems:
        try:
            trs._validate(db, transporter.id, area.id, value, frm, cfa_id=cfa_id)
        except BusinessError as e:
            problems.append(str(e))
    if problems:
        return {"prepared": False, "problems": problems}
    cur = trs.find(db, transporter.id, area.id, today, cfa_id=cfa_id)
    if cur.found and _far(value, cur.rate_per_case):
        hint = f" Did you mean ₹{(value / 100).quantize(Decimal('0.01'))}?" if value >= cur.rate_per_case * 10 else ""
        warns.append(f"₹{value} per case is far from the current ₹{cur.rate_per_case}.{hint}")
    elif not cur.found and _far(value, usual_rate(db, area.id, today)):
        warns.append(f"₹{value} per case is far from the usual ₹{usual_rate(db, area.id, today)} for {area.name}.")
    p = OsaiProposal(created_by_id=user.id, cfa_id=cfa_id, kind=OsaiProposal.RATE, status=OsaiProposal.DRAFT,
                     data={"transporter_id": transporter.id, "name": transporter.name,
                           "rates": [{"location_id": area.id, "area": area.name, "rate": str(value),
                                      "effective_from": frm.isoformat(),
                                      "current": str(cur.rate_per_case) if cur.found else None}]},
                     warnings=warns, action_id=action_id)
    db.add(p)
    db.flush()
    return {"prepared": True, "proposal": p}


def card(p: OsaiProposal) -> dict:
    """What the panel shows (real names: this never goes to the AI)."""
    d = p.data or {}
    lines = [f"{r['area']}: ₹{r['rate']} per case from {date.fromisoformat(r['effective_from']):%d-%m-%Y}"
             + (f" (now ₹{r['current']})" if r.get("current") else "") for r in d.get("rates", [])]
    title = (f"New transporter: {d.get('name')} ({'cash' if d.get('payment_mode') == 'CASH' else 'TBB'})"
             if p.kind == OsaiProposal.NEW_TRANSPORTER else f"Rate change: {d.get('name')}")
    return {"id": p.id, "kind": p.kind, "status": p.status, "title": title, "lines": lines,
            "warnings": p.warnings or [], "depot": p.cfa.name if p.cfa else "every depot",
            "needs_mobile": p.kind == OsaiProposal.NEW_TRANSPORTER}


# ----------------------------------------------------------------------------- the person sends / approves
def _get(db: Session, pid: int) -> OsaiProposal:
    p = db.get(OsaiProposal, pid)
    if p is None:
        raise BusinessError("This draft is not there any more")
    return p


def submit(db: Session, user: User, pid: int, mobile: str | None = None) -> OsaiProposal:
    p = _get(db, pid)
    if p.created_by_id != user.id:
        raise BusinessError("Only the person who asked for this draft can send it")
    if p.status != OsaiProposal.DRAFT:
        raise BusinessError("This draft was already sent")
    if p.kind == OsaiProposal.NEW_TRANSPORTER:
        mob = re.sub(r"\D", "", mobile or "")[-10:]
        if mob and len(mob) != 10:
            raise BusinessError("Mobile number: 10 digits")
        p.data = {**(p.data or {}), "mobile": mob or None}
    p.status, p.submitted_at = OsaiProposal.SUBMITTED, utcnow()
    audit.log(db, user, "OSAI_PROPOSAL_SUBMITTED", MODULE, record_type="OsaiProposal", record_id=p.id,
              ref=card(p)["title"], details={"kind": p.kind, "depot_id": p.cfa_id})
    db.flush()
    return p


def cancel(db: Session, user: User, pid: int) -> None:
    p = _get(db, pid)
    if p.created_by_id != user.id or p.status not in (OsaiProposal.DRAFT, OsaiProposal.SUBMITTED):
        raise BusinessError("This draft cannot be removed now")
    p.status = OsaiProposal.CANCELLED
    audit.log(db, user, "OSAI_PROPOSAL_CANCELLED", MODULE, record_type="OsaiProposal", record_id=p.id, ref=card(p)["title"])
    db.flush()


def waiting_for(db: Session, user: User) -> list[OsaiProposal]:
    """Sent drafts this person may decide: ai.approve, and the draft is for a depot they can see."""
    if not user.can("ai.approve"):
        return []
    rows = list(db.scalars(select(OsaiProposal).where(OsaiProposal.status == OsaiProposal.SUBMITTED)
                           .order_by(OsaiProposal.submitted_at)))
    if user.all_cfas:
        return rows
    mine = {c.id for c in visible_cfas(db, user, active_only=False)}
    return [p for p in rows if p.cfa_id in mine]


def _may_decide(db: Session, user: User, p: OsaiProposal) -> None:
    if p.status != OsaiProposal.SUBMITTED:
        raise BusinessError("This draft is not waiting for approval")
    if p not in waiting_for(db, user):
        raise BusinessError("You are not allowed to approve this")


def approve(db: Session, user: User, pid: int, note: str | None = None) -> OsaiProposal:
    """Create what was prepared, through the rate-card service, in the caller's transaction (it commits)."""
    p = _get(db, pid)
    _may_decide(db, user, p)
    maker = db.get(User, p.created_by_id)
    d = p.data or {}
    why = f"Prepared by OSAI Helper (draft #{p.id}) for {maker.full_name if maker else 'unknown'}"
    if p.kind == OsaiProposal.NEW_TRANSPORTER:
        if db.scalar(select(Transporter.id).where(func.lower(Transporter.name) == d["name"].lower())):
            raise BusinessError(f"{d['name']} was added meanwhile - reject this draft and prepare a rate instead")
        code = next_code(db, Transporter)[1] or f"OSAI{p.id:04d}"
        t = Transporter(code=code, name=d["name"], payment_mode=d["payment_mode"], mobile=d.get("mobile"), is_active=True)
        if p.cfa_id:
            t.served_depots = [db.get(CFA, p.cfa_id)]
        db.add(t)
        db.flush()
        audit.log(db, user, "MASTER_CREATED", "MASTER", record_type="Transporter", record_id=t.id, ref=t.code,
                  reason=why, details={"name": t.name, "payment_mode": t.payment_mode, "osai_proposal": p.id,
                                       "serves": p.cfa.name if p.cfa else "every depot"})
        tid = t.id
    else:
        tid = d["transporter_id"]
        if db.get(Transporter, tid) is None:
            raise BusinessError("The transporter is not in CTDMS any more")
    made = []
    for r in d.get("rates", []):
        rate = trs.propose(db, maker or user, transporter_id=tid, location_id=r["location_id"],
                           rate_per_case=Decimal(r["rate"]), effective_from=date.fromisoformat(r["effective_from"]),
                           reason=why, source="OSAI", check_permission=False, cfa_id=p.cfa_id)
        if rate.status == RateStatus.PENDING_APPROVAL:       # approval switched off: propose() already approved it
            trs.approve(db, user, rate, remarks=f"Approved with OSAI draft #{p.id}" + (f": {note}" if note else ""),
                        _skip_checks=True)
        made.append(rate.id)
    p.status, p.decided_by_id, p.decided_at = OsaiProposal.APPROVED, user.id, utcnow()
    p.decision_note, p.result = (note or "").strip() or None, {"transporter_id": tid, "rate_ids": made}
    audit.log(db, user, "OSAI_PROPOSAL_APPROVED", MODULE, record_type="OsaiProposal", record_id=p.id,
              ref=card(p)["title"], reason=note,
              details={"self_approved": user.id == p.created_by_id, "transporter_id": tid, "rate_ids": made})
    db.flush()
    return p


def reject(db: Session, user: User, pid: int, note: str) -> OsaiProposal:
    p = _get(db, pid)
    _may_decide(db, user, p)
    if not note or len(note.strip()) < 3:
        raise BusinessError("Say why it is rejected")
    p.status, p.decided_by_id, p.decided_at, p.decision_note = OsaiProposal.REJECTED, user.id, utcnow(), note.strip()
    audit.log(db, user, "OSAI_PROPOSAL_REJECTED", MODULE, record_type="OsaiProposal", record_id=p.id,
              ref=card(p)["title"], reason=note.strip())
    db.flush()
    return p
