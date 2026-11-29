"""v1.9: a late invoice added to a gatepass before it goes out.

The customer's other invoice is already packed and labelled; one more invoice of the SAME customer turns up. Either its
goods go inside cartons that already exist (those cartons now carry both invoices - same codes, so scans already done stay
valid) or in new cartons made for this gatepass. The gatepass, its labels and its Garage Pawati are brought up to date so
they can be reprinted; cartons that already carry freight are not charged twice.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CaseGroup, CaseStatus, DispatchAllocation, DispatchCase, DispatchMode, DispatchSlip, DispatchSlipLine, Invoice,
    InvoiceStatus, RateLevel, User, utcnow,
)
from app.models.masters import ChargeBasis
from app.models.pawati import GaragePawati
from app.services import audit
from app.services import case_service as cs
from app.services import dispatch_service as ds
from app.services import pawati_service as pws
from app.services.errors import BusinessError
from app.services.scope import can_see_invoice
from app.services.utils import money, next_sequence_block

S = InvoiceStatus
ZERO = Decimal("0")
MODULE = "CASE"


def candidates(db: Session, user: User, slip: DispatchSlip) -> list[Invoice]:
    """Invoices that may still join this gatepass: same customer as one already on it, no labels, not on a gatepass."""
    custs = {ln.customer_id for ln in slip.lines}
    if not custs:
        return []
    out = []
    for inv in db.scalars(select(Invoice).where(Invoice.customer_id.in_(custs), Invoice.cfa_id == slip.cfa_id,
                                                Invoice.status.in_([s for s in S.PRE_SLIP if s != S.CANCELLED]))
                          .order_by(Invoice.invoice_date, Invoice.id).limit(200)):
        if can_see_invoice(user, inv) and not _has_cartons(db, inv) and not cs.active_group(db, inv):
            out.append(inv)
    return out


def _has_cartons(db: Session, inv: Invoice) -> bool:
    return db.scalar(select(DispatchCase.id).where(DispatchCase.invoice_id == inv.id,
                                                   DispatchCase.status != CaseStatus.VOID).limit(1)) is not None


def _check(db: Session, user: User, slip: DispatchSlip, inv: Invoice) -> None:
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    if slip.is_void:
        raise BusinessError(f"Gatepass {slip.dispatch_no} is void - make a new gatepass instead")
    if slip.gate_out_at:
        raise BusinessError(f"Gatepass {slip.dispatch_no} has already left the gate - the invoice needs its own gatepass")
    if slip.case_control != "REQUIRED":
        raise BusinessError(f"Gatepass {slip.dispatch_no} has no case labels yet - make them first")
    if not can_see_invoice(user, inv):
        raise BusinessError("Invoice not found")
    if inv.status not in S.PRE_SLIP or inv.status == S.CANCELLED:
        raise BusinessError(f"Invoice {inv.invoice_no} is already on a gatepass or closed")
    if inv.cfa_id != slip.cfa_id:
        raise BusinessError(f"Invoice {inv.invoice_no} belongs to another depot")
    if inv.customer_id not in {ln.customer_id for ln in slip.lines}:
        raise BusinessError(f"Invoice {inv.invoice_no} is another customer's - a late invoice must be of a customer "
                            "already on this gatepass")
    if _has_cartons(db, inv) or cs.active_group(db, inv):
        raise BusinessError(f"Invoice {inv.invoice_no} already has labels - it cannot be added as a late invoice")


def add_late_invoice(db: Session, user: User, slip: DispatchSlip, inv: Invoice, *, codes: list[str] | None = None,
                     new_cartons: int = 0) -> dict:
    """Add `inv` to the open gatepass: inside the cartons with these `codes`, or in `new_cartons` new cartons.
    Returns {"changed": [case ids to reprint], "new": [new case ids], "pawatis": [new Pawatis]}."""
    _check(db, user, slip, inv)
    codes = [c.strip() for c in (codes or []) if c and c.strip()]
    if bool(codes) == bool(new_cartons):
        raise BusinessError("Choose one: type the carton code(s) it is packed in, or the number of new cartons")
    if new_cartons and not (0 < new_cartons <= 5000):
        raise BusinessError("Enter the number of new cartons (1 to 5000)")
    if codes:
        out = _into_existing(db, user, slip, inv, codes)
    else:
        out = _new_cartons(db, user, slip, inv, new_cartons)
    # the invoice joins the gatepass like the others on it; a reprint of the gatepass brings it to "printed"
    first = next((ln for ln in slip.lines if ln.invoice_id != inv.id and ln.customer_id == inv.customer_id), None)
    other = first.invoice if first else None
    inv.dispatch_mode = slip.dispatch_mode
    inv.transporter_id = other.transporter_id if other else slip.transporter_id
    inv.outside_auto_id = slip.outside_auto_id
    inv.dispatch_date = slip.dispatch_date
    inv.dispatch_time = other.dispatch_time if other else None
    inv.dispatch_no = slip.dispatch_no
    inv.dispatch_slip_id = slip.id
    inv.slip_generated_at = utcnow()
    inv.slip_generated_by_id = user.id
    inv.print_count = 0
    old_status = inv.status
    inv.status = S.SLIP_GENERATED
    if not inv.verified_at:
        inv.verified_at, inv.verified_by_id = utcnow(), user.id
    slip.invoice_count = (slip.invoice_count or 0) + 1
    _refresh_totals(slip)
    db.flush()
    _rebuild_snapshot(db, user, slip, inv)
    out["pawatis"] = _update_pawatis(db, user, slip, inv, out.pop("alloc", None), out["mode"] == "EXISTING_CARTONS")
    audit.log(db, user, "SLIP_GENERATED", ds.MODULE, record_type="Invoice", record_id=inv.id, ref=inv.invoice_no,
              field="status", old=old_status, new=S.SLIP_GENERATED,
              details={"dispatch_no": slip.dispatch_no, "late": True, "cases": out["cartons_on_line"],
                       "freight": audit._s(out["freight"])})
    audit.log(db, user, "LATE_INVOICE_ADDED", MODULE, record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no,
              details={"invoice": inv.invoice_no, "how": out["mode"], "cartons": out["codes"],
                       "new_cartons": out["new_codes"], "freight": str(out["freight"]),
                       "pawatis": [p.pawati_no for p in out["pawatis"]]})
    return out


# ----------------------------------------------------------------------------- choice 1: inside existing cartons
def _into_existing(db: Session, user: User, slip: DispatchSlip, inv: Invoice, codes: list[str]) -> dict:
    cartons: list[DispatchCase] = []
    for code in codes:
        c = cs.find_case(db, code)
        if c is None:
            raise BusinessError(f"{code}: not a carton code of this system")
        if c.slip_id != slip.id or c.status == CaseStatus.VOID:
            raise BusinessError(f"Carton {code} is not on gatepass {slip.dispatch_no}")
        if c not in cartons:
            cartons.append(c)
    held = {c.invoice_id for c in cartons}
    if len(held) > 1 or any(db.get(Invoice, i).customer_id != inv.customer_id for i in held):
        raise BusinessError("Pick cartons that belong to one invoice of this customer")
    lead = db.get(Invoice, next(iter(held)))
    group_ids = {c.group_id for c in cartons}
    if len(group_ids) > 1:
        raise BusinessError("Pick cartons of one club (some of these carry other invoices)")
    gid = next(iter(group_ids))
    if gid:
        g = db.get(CaseGroup, gid)
        changed = [c for c in cs.cases_of(db, slip) if c.group_id == g.id]  # the whole club's labels list the new invoice
    else:
        g = cs.active_group(db, lead)  # the lead already leads a club (an earlier late invoice): join it
        if g is None:
            g = CaseGroup(customer_id=inv.customer_id, lead_invoice_id=lead.id, created_by_id=user.id,
                          cartons=len([c for c in cs.cases_of(db, slip) if c.invoice_id == lead.id]))
            db.add(g)
            db.flush()
            lead.case_group_id = g.id
        for c in cartons:
            c.group_id = g.id
        changed = cartons
    inv.case_group_id = g.id
    lead_line = next((ln for ln in slip.lines if ln.invoice_id == lead.id), None)
    line = DispatchSlipLine(invoice_id=inv.id, customer_id=inv.customer_id, location_id=inv.location_id, cases=0,
                            rate_per_case=None, freight=ZERO, extra_charge=ZERO,
                            consignment_no=lead_line.consignment_no if lead_line else None,
                            calc_note={"source": "CLUB", "cases": 0, "late": True,
                                       "note": f"packed inside the cartons of invoice {lead.invoice_no} - freight is "
                                               "charged there"})
    slip.lines.append(line)
    inv.freight_amount, inv.extra_charge, inv.freight_calculated_at = ZERO, ZERO, utcnow()
    inv.rate_level = RateLevel.MANUAL
    db.flush()
    return {"mode": "EXISTING_CARTONS", "changed": [c.id for c in changed], "new": [], "codes": [c.case_code for c in cartons],
            "new_codes": [], "freight": ZERO, "cartons_on_line": 0, "alloc": None}


# ----------------------------------------------------------------------------- choice 2: new cartons
def _new_cartons(db: Session, user: User, slip: DispatchSlip, inv: Invoice, n: int) -> dict:
    sibling = next((ln for ln in slip.lines if ln.customer_id == inv.customer_id and (ln.cases or 0) > 0), None)
    if sibling is None:
        raise BusinessError("No carton of this customer is on the gatepass - add the invoice inside a club instead")
    cno = sibling.consignment_no
    # freight: the customer's rate on this gatepass (a per-trip auto charges the trip once - nothing more here)
    alloc_src = db.scalars(select(DispatchAllocation).where(DispatchAllocation.line_id == sibling.id)
                           .order_by(DispatchAllocation.cases.desc())).first()
    per_trip = slip.dispatch_mode == DispatchMode.OUTSIDE_AUTO and slip.auto_method == ChargeBasis.PER_TRIP
    rate = None
    if slip.dispatch_mode != DispatchMode.SELF and not per_trip:
        rate = (alloc_src.rate_per_case if alloc_src is not None else sibling.rate_per_case) or ZERO
    freight = money(Decimal(n) * rate) if rate is not None else ZERO
    line = DispatchSlipLine(invoice_id=inv.id, customer_id=inv.customer_id, location_id=inv.location_id, cases=n,
                            rate_per_case=rate, freight=freight, extra_charge=ZERO, rate_id=sibling.rate_id,
                            consignment_no=cno,
                            calc_note={"source": "LATE", "cases": n, "rate": str(rate) if rate is not None else None,
                                       "amount": str(freight), "note": "late invoice in its own cartons, same rate as "
                                                                       "the customer's other invoice"})
    slip.lines.append(line)
    db.flush()
    alloc = None
    if alloc_src is not None:
        alloc = DispatchAllocation(slip_id=slip.id, line_id=line.id, invoice_id=inv.id, cases=n, rate_per_case=rate,
                                   receiving_transporter_id=alloc_src.receiving_transporter_id, freight=freight,
                                   lr_no=alloc_src.lr_no, lr_date=alloc_src.lr_date, calc_note=line.calc_note)
        db.add(alloc)
        db.flush()
    # the new cartons join the customer's consignment: every carton of it is renumbered k / total
    lines_of = {ln.id for ln in slip.lines if ln.consignment_no == cno and ln.id != line.id}
    existing = [c for c in cs.cases_of(db, slip) if c.line_id in lines_of]
    total = len(existing) + n
    training = cs._training()
    first = next_sequence_block(db, "CASE:TRAINING" if training else "CASE:LIVE", n)
    new = [DispatchCase(case_code=cs.make_code(first + k, training=training), invoice_id=inv.id, slip_id=slip.id,
                        line_id=line.id, seq_in_invoice=k + 1, seq_in_consignment=len(existing) + k + 1,
                        consignment_total=total, allocation_id=alloc.id if alloc is not None else None)
           for k in range(n)]
    db.add_all(new)
    for c in existing:
        c.consignment_total = total
    if inv.boxes is None:
        inv.boxes, inv.boxes_source = n, "MANUAL"
    inv.freight_amount, inv.rate_per_box, inv.extra_charge = freight, rate, ZERO
    inv.rate_level, inv.freight_basis, inv.freight_calculated_at = sibling.invoice.rate_level, sibling.invoice.freight_basis, utcnow()
    slip.total_cases = (slip.total_cases or 0) + n
    db.flush()
    return {"mode": "NEW_CARTONS", "changed": [c.id for c in existing] + [c.id for c in new], "new": [c.id for c in new],
            "codes": [], "new_codes": [c.case_code for c in new], "freight": freight, "cartons_on_line": n, "alloc": alloc}


# ----------------------------------------------------------------------------- gatepass totals, snapshot, Pawati
def _refresh_totals(slip: DispatchSlip) -> None:
    slip.freight_total = sum((ln.freight or ZERO for ln in slip.lines), ZERO)
    slip.total_charge = money(slip.freight_total + (slip.pickup_charge or ZERO) + (slip.auto_charge or ZERO))
    paid, total = slip.amount_paid or ZERO, slip.total_charge
    slip.payment_status = "NIL" if total == 0 else ("PAID" if paid >= total else ("PARTIAL" if paid > 0 else "TBB"))


def _rebuild_snapshot(db: Session, user: User, slip: DispatchSlip, inv: Invoice) -> None:
    """The printed gatepass is built from the snapshot: rebuild it with the same builder so a reprint lists the invoice."""
    old = dict(slip.snapshot or {})
    planned = [ds.PlannedLine(ln.invoice, ln.cases or 0, ln.rate_per_case, ln.freight or ZERO,
                              ln.invoice.rate_level or RateLevel.MANUAL, extra=ln.extra_charge or ZERO,
                              note=ln.calc_note, grouped=bool(ln.invoice.case_group_id))
               for ln in slip.lines if ln.invoice is not None]
    receivers = {a.receiving_transporter_id: a.transporter for a in db.scalars(
        select(DispatchAllocation).where(DispatchAllocation.slip_id == slip.id))}
    totals = {"receivers": list(receivers.values()), "invoices": len(planned), "cases": slip.total_cases,
              "freight": slip.freight_total, "pickup": slip.pickup_charge or ZERO, "auto": slip.auto_charge or ZERO,
              "total": slip.total_charge, "paid": slip.amount_paid or ZERO,
              "balance": slip.total_charge - (slip.amount_paid or ZERO), "payment_status": slip.payment_status,
              "mode": slip.dispatch_mode, "transporter": slip.transporter, "auto_obj": slip.outside_auto,
              "date": slip.dispatch_date, "auto_method": slip.auto_method, "trip_charge": slip.trip_charge}
    new = ds._gatepass_snapshot(db, slip, planned, totals, slip.generated_by or user)
    for k in ("dispatch_time", "generated_at", "prepared_by", "exceptions"):
        if k in old:
            new[k] = old[k]
    new["late_invoices"] = list(old.get("late_invoices") or []) + [inv.invoice_no]
    slip.snapshot = new


def _update_pawatis(db: Session, user: User, slip: DispatchSlip, inv: Invoice, alloc: DispatchAllocation | None,
                    into_existing: bool) -> list[GaragePawati]:
    """Make the affected Garage Pawati again (new number, old one cancelled) so a reprint lists the new invoice."""
    if not pws.applies(slip):
        return []
    live = pws.active(db, slip)
    if into_existing:
        lead_id = db.get(CaseGroup, inv.case_group_id).lead_invoice_id
        hit = [p for p in live if any(ln.invoice_id == lead_id for ln in p.lines)]
        out: list[GaragePawati] = []
        for p in hit:
            out += pws.supersede_for_late(db, user, slip, p)
        return out
    if alloc is None:
        return []
    same = next((p for p in live if p.receiving_transporter_id == alloc.receiving_transporter_id
                 and p.customer_id == inv.customer_id and p.company_id == inv.company_id), None)
    if same is not None:
        return pws.supersede_for_late(db, user, slip, same, [alloc])
    return pws._build(db, user, slip, [alloc])
