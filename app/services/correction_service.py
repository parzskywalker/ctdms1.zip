"""v1.9 corrections by the Depot Manager: change the garage of a Garage Pawati, correct an invoice (typing mistakes).

Both are audited field by field and leave a plain trace on the gatepass (it prints from its snapshot, so the snapshot is
refreshed here)."""
from __future__ import annotations

import copy
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Customer, DispatchAllocation, DispatchCase, DispatchException, DispatchSlip, DispatchSlipLine, ExceptionCode,
    GaragePawati, GaragePawatiLine, Invoice, InvoiceStatus, PawatiStatus, Transporter, User, utcnow,
)
from app.services import audit
from app.services import customer_area_service as cas
from app.services.errors import BusinessError
from app.services.utils import fiscal_year, local_now, money

REASON_AFTER = timedelta(hours=24)


def _is_admin(user: User) -> bool:
    return bool(user.role and user.role.code == "ADMIN")


# ----------------------------------------------------------------------------- change the garage of a Pawati
def reason_needed(slip: DispatchSlip) -> bool:
    """No reason is asked until the trip has been gone out for 24 hours."""
    return bool(slip.gate_out_at and utcnow() - slip.gate_out_at >= REASON_AFTER)


def can_change_garage(user: User) -> bool:
    return user.can("exception.approve") or _is_admin(user)


def change_garage(db: Session, user: User, p: GaragePawati, new_transporter_id: int, rate_choice: str = "NEW",
                  manual_rate=None, reason: str | None = None) -> GaragePawati:
    """The local auto reached a garage that had closed: another garage takes the goods. Same Pawati number; the invoices'
    receiving transporter, freight, LR Pending and the gatepass follow. rate_choice NEW = the new garage's own rate for
    the area (a typed rate when it has none), KEEP = the old rate."""
    from app.services import dispatch_service as ds
    from app.services import transporter_rate_service as trs
    if not can_change_garage(user):
        raise BusinessError("Only the Depot Manager can change the garage of a Garage Pawati")
    if p.status == PawatiStatus.CANCELLED:
        raise BusinessError("This Pawati is cancelled")
    slip = db.get(DispatchSlip, p.slip_id)
    if slip.is_void:
        raise BusinessError("This gatepass is void")
    new = db.get(Transporter, new_transporter_id or 0)
    if not new or not new.is_active:
        raise BusinessError("Choose the new garage (an active transporter)")
    old = db.get(Transporter, p.receiving_transporter_id)
    if new.id == old.id:
        raise BusinessError(f"{old.name} is already the garage of this Pawati")
    reason = (reason or "").strip()
    if reason_needed(slip) and len(reason) < 5:
        raise BusinessError("The trip left more than 24 hours ago - give a reason (at least 5 characters)")
    if rate_choice not in ("NEW", "KEEP"):
        raise BusinessError("Choose the rate: the new garage's rate, or keep the old rate")
    allocs = [db.get(DispatchAllocation, l.allocation_id) for l in p.lines]
    invs = {a.invoice_id: db.get(Invoice, a.invoice_id) for a in allocs}
    for a in allocs:
        inv = invs[a.invoice_id]
        if a.lr_no or (inv.lr_no and inv.transporter_id == old.id):
            raise BusinessError(f"Invoice {inv.invoice_no} already has LR {a.lr_no or inv.lr_no} of {old.name} - "
                                "clear the LR first")
        why = ds.lr_locked_reason(db, inv)
        if why:
            raise BusinessError(f"Invoice {inv.invoice_no} is {why} - the garage cannot be changed")
        if db.scalar(select(DispatchAllocation.id).where(DispatchAllocation.line_id == a.line_id,
                                                         DispatchAllocation.receiving_transporter_id == new.id)):
            raise BusinessError(f"{new.name} already carries part of invoice {inv.invoice_no} on this trip")
    typed = None
    if manual_rate not in (None, ""):
        try:
            typed = money(Decimal(str(manual_rate)))
        except (InvalidOperation, ValueError) as e:
            raise BusinessError("The rate per carton must be a number") from e
        if typed < 0 or typed > 100000:
            raise BusinessError("The rate per carton looks wrong")
    plan = []
    for a in allocs:
        inv = invs[a.invoice_id]
        if rate_choice == "KEEP":
            rate, src = a.rate_per_case or Decimal("0"), "KEPT_OLD_RATE"
        else:
            lk = trs.find(db, new.id, inv.location_id, slip.dispatch_date, cfa_id=inv.cfa_id, company_id=inv.company_id)
            if lk.found:
                rate, src = lk.rate_per_case, "TRANSPORTER_CARD"
            elif typed is not None:
                rate, src = typed, "TYPED"
            else:
                raise BusinessError(f"{new.name} has no rate for {inv.location.name} - type the rate per carton, "
                                    "or keep the old rate")
        plan.append((a, rate, src))
    old_freight = sum((a.freight for a in allocs), Decimal("0"))
    for a, rate, src in plan:
        a.receiving_transporter_id = new.id
        a.rate_per_case = rate
        a.freight = money(Decimal(a.cases) * rate)
        a.calc_note = {"source": src, "rate": str(rate), "cases": a.cases, "amount": str(a.freight),
                       "area": invs[a.invoice_id].location.name, "changed_from": old.name}
    db.flush()
    for inv_id, inv in invs.items():  # invoices and gatepass lines follow
        mine = list(db.scalars(select(DispatchAllocation).where(DispatchAllocation.invoice_id == inv_id,
                                                                DispatchAllocation.slip_id == slip.id)))
        total = sum((a.freight for a in mine), Decimal("0"))
        inv.freight_amount = total
        inv.rate_per_box = (mine[0].rate_per_case if len(mine) == 1
                            else (total / (inv.boxes or 1)).quantize(Decimal("0.01")))
        if inv.transporter_id == old.id:  # the receiver with most cases carries the invoice, as when the gatepass was made
            inv.transporter_id = max(mine, key=lambda x: x.cases).receiving_transporter_id
        for ln in db.scalars(select(DispatchSlipLine).where(DispatchSlipLine.slip_id == slip.id,
                                                            DispatchSlipLine.invoice_id == inv_id)):
            ln.freight, ln.rate_per_case = total, inv.rate_per_box
    db.flush()
    lines = list(db.scalars(select(DispatchSlipLine).where(DispatchSlipLine.slip_id == slip.id)))
    slip.freight_total = sum((l.freight for l in lines), Decimal("0"))
    slip.total_charge = money(slip.freight_total + (slip.pickup_charge or 0) + (slip.auto_charge or 0))
    paid = slip.amount_paid or Decimal("0")
    slip.payment_status = ("NIL" if slip.total_charge == 0 else "PAID" if paid >= slip.total_charge
                           else "PARTIAL" if paid > 0 else "TBB")
    receivers = {x for (x,) in db.execute(select(DispatchAllocation.receiving_transporter_id)
                                          .where(DispatchAllocation.slip_id == slip.id))}
    if slip.transporter_id is not None or len(receivers) == 1:
        slip.transporter_id = next(iter(receivers)) if len(receivers) == 1 else None
    p.receiving_transporter_id = new.id
    p.freight = money(sum((a.freight for a in allocs), Decimal("0")))
    snap = copy.deepcopy(p.snapshot or {})
    snap["garage"], snap["garage_city"] = new.name, new.city or ""
    snap["changed_from"] = {"garage": old.name, "on": local_now().strftime("%d-%m-%Y %H:%M"), "by": user.full_name}
    p.snapshot = snap
    why = f"{old.name} -> {new.name}" + (f" ({reason})" if reason else "")
    _refresh_slip_snapshot(db, slip, invs.values(), receivers, why)
    audit.log(db, user, "PAWATI_GARAGE_CHANGED", "PAWATI", record_type="GaragePawati", record_id=p.id,
              ref=f"{p.cfa.code}/{p.pawati_no}", field="garage", old=old.name, new=new.name, reason=reason or None,
              details={"rate_choice": rate_choice, "rates": sorted({str(r) for _, r, _ in plan}),
                       "freight_before": str(old_freight), "freight_after": str(p.freight),
                       "gatepass": slip.dispatch_no, "gone_out": bool(slip.gate_out_at),
                       "invoices": [i.invoice_no for i in invs.values()]})
    db.add(DispatchException(kind="GARAGE_CHANGE", slip_id=slip.id, invoice_id=next(iter(invs.values())).id,
                             user_id=user.id, reason=f"Pawati {p.pawati_no}: garage {why}"))
    db.flush()
    return p


def _refresh_slip_snapshot(db: Session, slip: DispatchSlip, invs, receivers: set, why: str) -> None:
    """The gatepass prints from its snapshot: bring receivers, freight and totals up to date."""
    snap = copy.deepcopy(slip.snapshot or {})
    by_no = {(i.invoice_no, i.company.code): i for i in invs}
    for g in snap.get("groups", []):
        total = Decimal("0")
        for row in g.get("invoices", []):
            inv = by_no.get((row.get("invoice_no"), row.get("company_code")))
            if inv is not None:
                row["freight"] = str(inv.freight_amount)
                row["rate"] = str(inv.rate_per_box) if inv.rate_per_box is not None else None
            total += Decimal(row.get("freight") or 0)
        g["freight"] = str(total)
    snap["receivers"] = [{"code": t.code, "name": t.name}
                         for t in db.scalars(select(Transporter).where(Transporter.id.in_(receivers)))]
    tr = db.get(Transporter, slip.transporter_id) if slip.transporter_id else None
    snap["transporter"] = ({**(snap.get("transporter") or {}), "code": tr.code, "name": tr.name, "city": tr.city,
                            "contact": tr.contact_person, "mobile": tr.mobile, "gstin": tr.gstin,
                            "address": tr.address} if tr else None)
    t = dict(snap.get("totals") or {})
    t.update(freight=str(slip.freight_total), total=str(slip.total_charge), payment_status=slip.payment_status,
             balance=str(slip.total_charge - (slip.amount_paid or 0)))
    snap["totals"] = t
    snap["exceptions"] = [*(snap.get("exceptions") or []), {"kind": "Garage changed", "invoice": None, "reason": why}]
    slip.snapshot = snap


# ----------------------------------------------------------------------------- correct an invoice
def can_correct_invoice(user: User, inv: Invoice) -> bool:
    if inv.status == InvoiceStatus.CANCELLED:
        return False
    if inv.status == InvoiceStatus.DISPATCHED:
        return _is_admin(user)
    return user.can("exception.approve") or _is_admin(user)


def correct_invoice(db: Session, user: User, inv: Invoice, *, invoice_no: str, customer_id: int | None,
                    invoice_date, reason: str) -> list[str]:
    """Fix typing mistakes in the invoice number, customer and date. Returns the names of the fields changed."""
    if not can_correct_invoice(user, inv):
        raise BusinessError("Only the Administrator can correct an invoice after it is dispatched" if
                            inv.status == InvoiceStatus.DISPATCHED else
                            "Only the Depot Manager can correct an invoice" if inv.status != InvoiceStatus.CANCELLED
                            else "A cancelled invoice cannot be corrected")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise BusinessError("Give a reason (at least 5 characters)")
    new_no = (invoice_no or "").strip()
    if not new_no or len(new_no) > 50:
        raise BusinessError("Type the invoice number")
    cust = db.get(Customer, customer_id) if customer_id else inv.customer
    if not cust:
        raise BusinessError("Choose the customer")
    new_date = invoice_date or inv.invoice_date
    if inv.dispatch_date and new_date > inv.dispatch_date:
        raise BusinessError("The invoice date cannot be after the dispatch date")
    fy = fiscal_year(new_date)
    if new_no != inv.invoice_no or fy != inv.fiscal_year:
        dup = db.scalar(select(Invoice.id).where(Invoice.company_id == inv.company_id, Invoice.cfa_id == inv.cfa_id,
                                                 Invoice.fiscal_year == fy, Invoice.invoice_no == new_no,
                                                 Invoice.id != inv.id))
        if dup:
            raise BusinessError(f"Invoice {new_no} already exists for this company and depot in {fy}")
    old = {"invoice_no": inv.invoice_no, "customer": inv.customer.name, "invoice_date": inv.invoice_date}
    changes: dict[str, tuple] = {}
    if new_no != inv.invoice_no:
        changes["invoice_no"] = (inv.invoice_no, new_no)
    area = None
    if cust.id != inv.customer_id:
        changes["customer"] = (f"{inv.customer.code} {inv.customer.name}", f"{cust.code} {cust.name}")
        area = cas.resolve(db, cust)  # v1.11.1: the area follows the new customer
        if area.location is not None and area.location.id != inv.location_id:
            changes["location"] = (inv.location.name if inv.location else "-", area.location.name)
    if new_date != inv.invoice_date:
        changes["invoice_date"] = (inv.invoice_date.isoformat(), new_date.isoformat())
    if not changes:
        raise BusinessError("Nothing was changed")
    old_no, old_cust_id = inv.invoice_no, inv.customer_id
    inv.invoice_no, inv.invoice_date, inv.fiscal_year = new_no, new_date, fy
    if cust.id != old_cust_id:
        inv.customer_id = cust.id
        inv.customer_location_id = None
        if area is not None and inv.status in InvoiceStatus.PRE_SLIP:
            if inv.exception_code in (ExceptionCode.AREA_AMBIGUOUS, ExceptionCode.AREA_MISMATCH):
                inv.exception_code = inv.exception_reason = None  # held for the old customer's area
            cas.apply_to_invoice(inv, area, mismatch_holds=False)  # several places, no default: waits for a choice
        elif area is not None and area.location is not None:
            inv.location_id = area.location.id
            inv.customer_location_id = area.delivery.id if area.delivery else None
    db.flush()
    db.expire(inv, ["customer", "location"])
    if area is not None:
        from app.services.invoice_service import apply_freight
        apply_freight(db, inv, user, reason=reason, audit_it=True)  # before the gatepass only; frozen after
    for fld, (o, n) in changes.items():
        audit.log(db, user, "INVOICE_CORRECTED", "INVOICE", record_type="Invoice", record_id=inv.id, ref=new_no,
                  field=fld, old=o, new=n, reason=reason,
                  details={"status": inv.status, "dispatch_no": inv.dispatch_no})
    if inv.dispatch_slip_id:
        _refresh_after_correction(db, inv, old_no, old_cust_id)
        db.add(DispatchException(kind="INVOICE_FIX", slip_id=inv.dispatch_slip_id, invoice_id=inv.id, user_id=user.id,
                                 reason="Invoice corrected: " + "; ".join(f"{k} {o} -> {n}" for k, (o, n) in changes.items())
                                        + f" ({reason})"))
    db.flush()
    return list(changes)


def _refresh_after_correction(db: Session, inv: Invoice, old_no: str, old_cust_id: int) -> None:
    """The gatepass prints from its snapshot and the Pawati holds the bill numbers: bring both in line."""
    slip = db.get(DispatchSlip, inv.dispatch_slip_id)
    cust = db.get(Customer, inv.customer_id)
    if cust.id != old_cust_id:
        for ln in db.scalars(select(DispatchSlipLine).where(DispatchSlipLine.slip_id == slip.id,
                                                            DispatchSlipLine.invoice_id == inv.id)):
            ln.customer_id, ln.location_id = cust.id, inv.location_id
    snap = copy.deepcopy(slip.snapshot or {})
    row = None
    for g in snap.get("groups", []):
        for r in g.get("invoices", []):
            if r.get("invoice_no") == old_no and r.get("company_code") == inv.company.code:
                row, src = r, g
                break
        if row:
            break
    if row is not None:
        row["invoice_no"] = inv.invoice_no
        row["invoice_date"] = inv.invoice_date.strftime("%d-%m-%Y")
        if cust.id != old_cust_id:
            src["invoices"].remove(row)
            dest = next((g for g in snap["groups"] if g["customer"].get("code") == cust.code), None)
            if dest is None:
                lo = inv.location
                dest = {"customer": {"code": cust.code, "name": cust.name, "type": cust.type_label,
                                     "address": cust.delivery_address or cust.billing_address, "city": cust.city,
                                     "contact": cust.contact_person, "phone": cust.contact_phone,
                                     "whatsapp": cust.whatsapp, "gstin": cust.gstin},
                        "location": {"code": lo.code, "name": lo.name, "route": lo.route, "zone": lo.zone},
                        "invoices": [], "cases": 0, "freight": "0", "extra": "0"}
                snap["groups"].append(dest)
            dest["invoices"].append(row)
            for g in (src, dest):
                g["cases"] = sum(int(r.get("cases") or 0) for r in g["invoices"])
                g["freight"] = str(sum((Decimal(r.get("freight") or 0) for r in g["invoices"]), Decimal("0")))
                g["extra"] = str(sum((Decimal(r.get("extra") or 0) for r in g["invoices"]), Decimal("0")))
            snap["groups"] = [g for g in snap["groups"] if g["invoices"]]
        if snap.get("invoice_no") == old_no:
            snap["invoice_no"] = inv.invoice_no
    slip.snapshot = snap
    # Garage Pawatis of this trip that carry the invoice
    # (no DISTINCT over the Pawati row: PostgreSQL cannot compare its JSON snapshot)
    for p in db.scalars(select(GaragePawati).where(GaragePawati.slip_id == slip.id, GaragePawati.id.in_(
            select(GaragePawatiLine.pawati_id).where(GaragePawatiLine.invoice_id == inv.id))).order_by(GaragePawati.id)):
        nos = list(dict.fromkeys(i.invoice_no for i in db.scalars(
            select(Invoice).join(GaragePawatiLine, GaragePawatiLine.invoice_id == Invoice.id)
            .where(GaragePawatiLine.pawati_id == p.id).order_by(GaragePawatiLine.id))))
        p.bill_nos = ", ".join(nos)
        if cust.id != old_cust_id:
            others = [l for l in p.lines if l.invoice_id != inv.id]
            if others:  # a Pawati is per customer: the corrected invoice gets one of its own
                continue
            p.customer_id, p.location_id = cust.id, inv.location_id
            ps = copy.deepcopy(p.snapshot or {})
            ps["to"] = cust.name
            ps["to_place"] = inv.location.name if inv.location else ""
            p.snapshot = ps


def reprint_links(db: Session, inv: Invoice) -> dict:
    """What to reprint after a correction: the labels (printed live from the invoice) and the gate pass."""
    out = {"labels": None, "gatepass": None}
    cases = list(db.scalars(select(DispatchCase).where(DispatchCase.invoice_id == inv.id,
                                                       DispatchCase.status != "VOID")))
    if inv.dispatch_slip_id:
        out["gatepass"] = f"/gatepass/{inv.dispatch_slip_id}"
        if any(c.slip_id for c in cases):
            out["labels"] = f"/gatepass/{inv.dispatch_slip_id}/labels?show=all"
    if cases and out["labels"] is None:
        out["labels"] = f"/labels-desk/{inv.id}/print"
    return out
