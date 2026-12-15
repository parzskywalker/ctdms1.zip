"""Case identity and labels (v1.7): every physical carton of a gatepass gets its own barcode.

* Code = 9-digit number + 1 check digit, digits only (Code 128). Digits only because keyboard-wedge scanners mis-type
  letters under some keyboard layouts / Caps Lock. The invoice, company and customer are stored on the case and printed
  as text - the code never replaces the invoice number.
* Codes of the live database stay below 900,000,000; a Guided Training practice database starts at 900,000,000, so a
  practice label can never be mistaken for a real one at the gate.
* A gatepass reserves all its numbers with ONE counter update (block reservation).
* Case control is mandatory (v1.7.2): every new gatepass gets its cases (`case_control = REQUIRED`). A gatepass made
  before v1.7 (`LEGACY`) that has not gone out yet cannot leave until `convert_legacy` has made its case labels.
* A reprint keeps the code. A voided gatepass / cancelled invoice voids its cases; a regenerated gatepass gets new codes.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CaseGroup, CaseScan, CaseStatus, DispatchCase, DispatchSlip, Invoice, LabelPrintLog, User, utcnow
from app.services import audit
from app.services.errors import BusinessError
from app.services.hindi import to_hindi
from app.services.utils import next_sequence_block

MODULE = "CASE"
TRAINING_BASE = 900_000_000
LIVE_LIMIT = TRAINING_BASE - 1


PLAIN = "PLAIN_LABELS"  # v1.9: audit module for Plain labels (no Tulsyan name and logo) - kept apart only there


def _plain_rule(db: Session, inv: Invoice) -> bool:
    """Settings › Case labels › labels.plain_rules: 'COMPANY:PREFIX, ...' (company code + how the number starts)."""
    from app.services import settings_service as cfg
    no, code = (inv.invoice_no or "").upper(), (inv.company.code if inv.company else "").upper()
    for part in (cfg.get(db, "labels.plain_rules") or "").split(","):
        co, _, prefix = part.strip().upper().partition(":")
        if co and prefix and co == code and no.startswith(prefix):
            return True
    return False


def is_plain(db: Session, inv: Invoice) -> bool:
    """Plain labels for this invoice: the choice made on Labels to Print, else the Settings rule."""
    return inv.plain_labels if inv.plain_labels is not None else _plain_rule(db, inv)


def set_plain(db: Session, user: User, inv: Invoice, plain: bool) -> None:
    """Switch an invoice between Tulsyan and Plain labels (until it is dispatched)."""
    from app.models import InvoiceStatus
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    if inv.status in (InvoiceStatus.DISPATCHED, InvoiceStatus.CANCELLED):
        raise BusinessError(f"Invoice {inv.invoice_no} is {inv.status.lower()} - its labels can no longer change")
    old = is_plain(db, inv)
    inv.plain_labels = plain
    if old != plain:
        audit.log(db, user, "PLAIN_LABELS_ON" if plain else "PLAIN_LABELS_OFF", PLAIN, record_type="Invoice",
                  record_id=inv.id, ref=inv.invoice_no, field="LABELS", old="Plain" if old else "Tulsyan",
                  new="Plain" if plain else "Tulsyan")


def is_hindi(db: Session, inv: Invoice) -> bool:
    """v1.11.1 Hindi words on the labels: the choice made on Labels to Print, else the depot's Case Label Style."""
    if inv.label_hindi is not None:
        return inv.label_hindi
    return ((inv.cfa.label_style if inv.cfa else None) or "EN") in ("HI", "PHI")


def set_hindi(db: Session, user: User, inv: Invoice, hindi: bool) -> None:
    """Switch an invoice's labels between English and Hindi (until it is dispatched)."""
    from app.models import InvoiceStatus
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    if inv.status in (InvoiceStatus.DISPATCHED, InvoiceStatus.CANCELLED):
        raise BusinessError(f"Invoice {inv.invoice_no} is {inv.status.lower()} - its labels can no longer change")
    old = is_hindi(db, inv)
    inv.label_hindi = hindi
    if old != hindi:
        audit.log(db, user, "LABEL_LANGUAGE_CHANGED", MODULE, record_type="Invoice", record_id=inv.id,
                  ref=inv.invoice_no, field="LABEL_LANGUAGE", old="Hindi" if old else "English",
                  new="Hindi" if hindi else "English")


def _audit_plain_print(db: Session, user: User, invs: list[Invoice], action: str, **kw) -> None:
    plain = [i.invoice_no for i in invs if is_plain(db, i)]
    if plain:
        audit.log(db, user, action, PLAIN, ref=", ".join(plain)[:200], details={"invoices": plain}, **kw)


def check_digit(body: str) -> str:
    """Luhn (mod 10) check digit of a digit string."""
    total, double = 0, True
    for ch in reversed(body):
        d = int(ch)
        if double:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        double = not double
    return str((10 - total % 10) % 10)


def make_code(n: int, *, training: bool = False) -> str:
    if n < 1 or n > (TRAINING_BASE // 10 if training else LIVE_LIMIT):
        raise BusinessError("Case number range exhausted - contact support")
    body = f"{(TRAINING_BASE + n) if training else n:09d}"
    return body + check_digit(body)


def is_valid(code: str) -> bool:
    c = (code or "").strip()
    return len(c) == 10 and c.isdigit() and check_digit(c[:9]) == c[9]


def is_training(code: str) -> bool:
    return is_valid(code) and code.strip().startswith("9")


def _training() -> bool:
    from app.training import runtime
    return runtime.active() is not None


# ----------------------------------------------------------------------------- generation / voiding
def generate(db: Session, user: User, slip: DispatchSlip, *, lines: list | None = None, action: str = "CASES_GENERATED",
             reason: str | None = None) -> int:
    """Create the cases of a gatepass (one per carton), reserving their numbers in one step."""
    lines = [ln for ln in (slip.lines if lines is None else lines) if (ln.cases or 0) > 0]
    total = sum(ln.cases for ln in lines)
    if not total:
        return 0
    training = _training()
    first = next_sequence_block(db, "CASE:TRAINING" if training else "CASE:LIVE", total)
    per_cons: dict[int, int] = {}
    cons_total: dict[int, int] = {}
    for ln in lines:
        cons_total[ln.consignment_no or 0] = cons_total.get(ln.consignment_no or 0, 0) + ln.cases
    n = first
    from app.models import DispatchAllocation
    allocs: dict[int, list[int]] = {}  # line id -> one allocation id per case (receivers get their cases in order)
    for a in db.scalars(select(DispatchAllocation).where(DispatchAllocation.slip_id == slip.id).order_by(DispatchAllocation.id)):
        allocs.setdefault(a.line_id, []).extend([a.id] * a.cases)
    for ln in lines:
        key = ln.consignment_no or 0
        for k in range(1, ln.cases + 1):
            per_cons[key] = per_cons.get(key, 0) + 1
            owners = allocs.get(ln.id) or []
            db.add(DispatchCase(case_code=make_code(n, training=training), invoice_id=ln.invoice_id, slip_id=slip.id,
                                line_id=ln.id, seq_in_invoice=k, seq_in_consignment=per_cons[key],
                                consignment_total=cons_total[key], allocation_id=owners[k - 1] if k <= len(owners) else None))
            n += 1
    slip.case_control = "REQUIRED"
    db.flush()
    audit.log(db, user, action, MODULE, record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no, reason=reason,
              details={"cases": total, "first": make_code(first, training=training),
                       "last": make_code(first + total - 1, training=training)})
    return total


# ----------------------------------------------------------------------------- v1.8 labels before the gatepass
def label_first_cartons(db: Session, invoice_id: int) -> list[DispatchCase]:
    """Live cartons of an invoice labelled at the label desk and not yet on any gatepass."""
    return list(db.scalars(select(DispatchCase).where(
        DispatchCase.invoice_id == invoice_id, DispatchCase.label_first.is_(True), DispatchCase.slip_id.is_(None),
        DispatchCase.status != CaseStatus.VOID).order_by(DispatchCase.seq_in_invoice)))


def cartons_to_ship(db: Session, invoice_id: int) -> list[DispatchCase]:
    """The cartons that go on the gatepass: those scanned onto a loading (v1.9 - a short load leaves the rest waiting),
    else every labelled carton."""
    cartons = label_first_cartons(db, invoice_id)
    return [c for c in cartons if c.loading_id] or cartons


def open_loading_of(db: Session, invoice_ids: list[int]) -> dict[int, str]:
    """invoice id -> 'L-0003 MH40AB1234' for invoices with cartons scanned onto a loading that is still OPEN."""
    from app.models import Loading
    db.flush()
    out: dict[int, str] = {}
    if not invoice_ids:
        return out
    for inv_id, lid, veh in db.execute(select(DispatchCase.invoice_id, Loading.id, Loading.vehicle_no).join(
            Loading, Loading.id == DispatchCase.loading_id).where(
            DispatchCase.invoice_id.in_(invoice_ids), DispatchCase.slip_id.is_(None), Loading.status == Loading.OPEN,
            DispatchCase.status != CaseStatus.VOID).distinct()):
        out[inv_id] = f"L-{lid:04d} {veh}"
    return out


def label_invoice(db: Session, user: User, inv: Invoice, count: int, reason: str | None = None) -> list[DispatchCase]:
    """Create the cartons of one invoice at the label desk (before any vehicle is planned). A count different from the
    invoice is an exception: only the Depot Manager (`exception.approve`) may confirm it, with a reason."""
    from app.models import DispatchException, DispatchExceptionKind, InvoiceStatus
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    if inv.status not in InvoiceStatus.PRE_SLIP:
        raise BusinessError(f"Invoice {inv.invoice_no} is already on a gatepass or closed")
    if label_first_cartons(db, inv.id):
        raise BusinessError(f"Invoice {inv.invoice_no} already has its labels - reprint them instead")
    if active_group(db, inv):
        raise BusinessError(f"Invoice {inv.invoice_no} is clubbed with other invoices - its labels are the club's labels "
                            "(un-club it first to label it alone)")
    if not count or count <= 0 or count > 5000:
        raise BusinessError("Enter the number of cartons (1 to 5000)")
    if inv.boxes and count != inv.boxes:
        if not user.can("exception.approve"):
            raise BusinessError(f"{count} cartons but the invoice says {inv.boxes}: the Depot Manager must confirm this")
        if len((reason or "").strip()) < 5:
            raise BusinessError("Give the reason for the different carton count (at least 5 characters)")
        db.add(DispatchException(kind=DispatchExceptionKind.BOX_COUNT, invoice_id=inv.id, user_id=user.id,
                                 reason=f"{count} cartons, invoice says {inv.boxes}: {reason.strip()}"))
        audit.log(db, user, "OVERRIDE_APPLIED", "OVERRIDE", record_type="Invoice", record_id=inv.id, ref=inv.invoice_no,
                  field="BOXES", old=inv.boxes, new=count, reason=reason)
        inv.boxes_source = "OVERRIDE"
        inv.boxes = count
    elif not inv.boxes:
        inv.boxes, inv.boxes_source = count, "MANUAL"
    training = _training()
    first = next_sequence_block(db, "CASE:TRAINING" if training else "CASE:LIVE", count)
    cartons = [DispatchCase(case_code=make_code(first + k - 1, training=training), invoice_id=inv.id, slip_id=None,
                            label_first=True, seq_in_invoice=k, seq_in_consignment=k, consignment_total=count)
               for k in range(1, count + 1)]
    db.add_all(cartons)
    db.flush()
    audit.log(db, user, "CASES_GENERATED", MODULE, record_type="Invoice", record_id=inv.id, ref=inv.invoice_no,
              details={"cases": count, "first": cartons[0].case_code, "last": cartons[-1].case_code, "label_first": True})
    return cartons


# ----------------------------------------------------------------------------- v1.9 clubbed invoices (shared cartons)
MAX_NOS_ON_LABEL = 6


def active_group(db: Session, inv: Invoice) -> CaseGroup | None:
    if not inv.case_group_id:
        return None
    g = db.get(CaseGroup, inv.case_group_id)
    return g if g is not None and g.voided_at is None else None


def group_invoices(db: Session, g: CaseGroup) -> list[Invoice]:
    """The invoices of a club, the lead (the one the cartons are filed under) first."""
    invs = list(db.scalars(select(Invoice).where(Invoice.case_group_id == g.id).order_by(Invoice.id)))
    return sorted(invs, key=lambda i: i.id != g.lead_invoice_id)


def is_member(db: Session, inv: Invoice) -> bool:
    """A clubbed invoice that is not the lead: it carries no cartons of its own."""
    g = active_group(db, inv)
    return g is not None and g.lead_invoice_id != inv.id


def with_group_mates(db: Session, invs: list[Invoice]) -> list[Invoice]:
    """The invoices plus every club-mate not in the list (a club moves as one)."""
    out = list(invs)
    have = {i.id for i in out}
    for inv in list(out):
        g = active_group(db, inv)
        for m in (group_invoices(db, g) if g else []):
            if m.id not in have and m.status != "CANCELLED":
                out.append(m)
                have.add(m.id)
    return out


def invoice_numbers_text(nos: list[str]) -> str:
    """Up to 6 numbers in full; more than 6: the first 5 and '+N more'."""
    if len(nos) <= MAX_NOS_ON_LABEL:
        return ", ".join(nos)
    return ", ".join(nos[:5]) + f" +{len(nos) - 5} more"


def club_invoices(db: Session, user: User, invs: list[Invoice], count: int, reason: str | None = None) -> CaseGroup:
    """Labels for several invoices of ONE customer packed in the same cartons: `count` cartons, each labelled with every
    invoice number. Before any gate pass; the invoices then move to the vehicle together.
    v1.9.5: an invoice's own labels are made void here - unprinted ones (print answered No) silently, printed ones only
    with a reason (the old stickers come off the cartons)."""
    from app.models import InvoiceStatus
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    invs = list({i.id: i for i in invs}.values())
    if len(invs) < 2:
        raise BusinessError("Tick at least 2 invoices to club")
    if len({i.customer_id for i in invs}) > 1:
        raise BusinessError("Club only invoices of one customer")
    old: list[DispatchCase] = []
    printed: list[str] = []
    for inv in invs:
        if inv.status not in InvoiceStatus.PRE_SLIP or inv.status == InvoiceStatus.CANCELLED:
            raise BusinessError(f"Invoice {inv.invoice_no} is already on a gatepass or closed")
        if active_group(db, inv):
            raise BusinessError(f"Invoice {inv.invoice_no} is already clubbed - un-club it first")
        own = label_first_cartons(db, inv.id)
        if any(c.loading_id for c in own):
            raise BusinessError(f"Invoice {inv.invoice_no}: its cartons are scanned onto a loading - "
                                "take them off the loading first")
        if any(c.status != CaseStatus.LABEL_PENDING for c in own):
            printed.append(inv.invoice_no)
        old += own
    if not count or count <= 0 or count > 5000:
        raise BusinessError("Enter the number of cartons (1 to 5000)")
    if printed and len((reason or "").strip()) < 5:
        raise BusinessError(f"Labels of {', '.join(printed)} are already printed: give the reason for clubbing "
                            "(at least 5 characters) - those labels become void")
    for c in old:
        c.status = CaseStatus.VOID
    invs.sort(key=lambda i: (i.invoice_date, i.id))
    lead = invs[0]
    g = CaseGroup(customer_id=lead.customer_id, lead_invoice_id=lead.id, cartons=count, created_by_id=user.id)
    db.add(g)
    db.flush()
    for inv in invs:
        inv.case_group_id = g.id
    training = _training()
    first = next_sequence_block(db, "CASE:TRAINING" if training else "CASE:LIVE", count)
    cartons = [DispatchCase(case_code=make_code(first + k - 1, training=training), invoice_id=lead.id, slip_id=None,
                            label_first=True, group_id=g.id, seq_in_invoice=k, seq_in_consignment=k,
                            consignment_total=count) for k in range(1, count + 1)]
    db.add_all(cartons)
    db.flush()
    nos = [i.invoice_no for i in invs]
    audit.log(db, user, "INVOICES_CLUBBED", MODULE, record_type="CaseGroup", record_id=g.id, ref=", ".join(nos)[:200],
              reason=(reason or "").strip() or None,
              details={"invoices": nos, "cartons": count, "first": cartons[0].case_code, "last": cartons[-1].case_code,
                       "customer": lead.customer.code, "voided_labels": [c.case_code for c in old][:200],
                       "printed_before": printed})
    return g


def unclub(db: Session, user: User, g: CaseGroup, reason: str | None = None) -> int:
    """Break a club before any gate pass: its cartons become VOID and the invoices can be labelled again on their own."""
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    if g.voided_at is not None:
        raise BusinessError("This club is already undone")
    invs = group_invoices(db, g)
    on_slip = db.scalar(select(func.count()).select_from(DispatchCase).where(
        DispatchCase.group_id == g.id, DispatchCase.slip_id.is_not(None), DispatchCase.status != CaseStatus.VOID))
    if on_slip or any(i.dispatch_slip_id for i in invs):
        raise BusinessError("These invoices are already on a gatepass - they can no longer be un-clubbed")
    n = _void(db, select(DispatchCase).where(DispatchCase.group_id == g.id))
    g.voided_at = utcnow()
    for inv in invs:
        inv.case_group_id = None
    db.flush()
    audit.log(db, user, "INVOICES_UNCLUBBED", MODULE, record_type="CaseGroup", record_id=g.id,
              ref=", ".join(i.invoice_no for i in invs)[:200], reason=reason,
              details={"invoices": [i.invoice_no for i in invs], "cartons_voided": n})
    return n


def record_invoice_print(db: Session, user: User, inv: Invoice, *, result: str, reason: str | None = None) -> int:
    """The label desk confirms what came out of the printer for one invoice's cartons (no gatepass yet)."""
    if result not in ("PRINTED", "FAILED"):
        raise BusinessError("Say whether the labels were printed or failed")
    cases = label_first_cartons(db, inv.id)
    if not cases:
        raise BusinessError("No labels to confirm for this invoice")
    reprint = all(c.status != CaseStatus.LABEL_PENDING for c in cases)
    if reprint:
        if not user.can("case.reprint"):
            raise BusinessError("You are not authorised to reprint case labels")
        # v1.8.10 (owner): a reprint asks no reason - it is still logged as a reprint and audited
    batch = (db.scalar(select(func.max(LabelPrintLog.batch_no)).where(LabelPrintLog.invoice_id == inv.id)) or 0) + 1
    for c in cases:
        db.add(LabelPrintLog(slip_id=None, invoice_id=inv.id, batch_no=batch, case_id=c.id, is_reprint=reprint,
                             reason=(reason or "").strip() or None, output="THERMAL", status=result,
                             printed_by_id=user.id))
        if result == "PRINTED" and c.status == CaseStatus.LABEL_PENDING:
            c.status = CaseStatus.LABELLED
    audit.log(db, user, "LABELS_REPRINTED" if reprint else ("LABELS_PRINTED" if result == "PRINTED" else "LABELS_FAILED"),
              MODULE, record_type="Invoice", record_id=inv.id, ref=inv.invoice_no, reason=reason,
              details={"batch": batch, "cases": len(cases), "result": result})
    if result == "PRINTED":
        g = active_group(db, inv)
        _audit_plain_print(db, user, group_invoices(db, g) if g else [inv],
                           "PLAIN_LABELS_REPRINTED" if reprint else "PLAIN_LABELS_PRINTED",
                           record_type="Invoice", record_id=inv.id)
    db.flush()
    return batch


def bind_or_generate(db: Session, user: User, slip: DispatchSlip) -> int:
    """Tie the labelled cartons of each invoice to the new gatepass; invoices without labels (urgent single trip, or labels
    first switched off) get their cartons made now, as before."""
    from app.models import DispatchAllocation, DispatchException
    allocs: dict[int, list[int]] = {}
    for a in db.scalars(select(DispatchAllocation).where(DispatchAllocation.slip_id == slip.id).order_by(DispatchAllocation.id)):
        allocs.setdefault(a.line_id, []).extend([a.id] * a.cases)
    cons_total: dict[int, int] = {}
    for ln in slip.lines:
        cons_total[ln.consignment_no or 0] = cons_total.get(ln.consignment_no or 0, 0) + (ln.cases or 0)
    per_cons: dict[int, int] = {}
    unlabelled, bound = [], 0
    for ln in slip.lines:
        cartons = cartons_to_ship(db, ln.invoice_id)   # v1.9: scanned onto a loading - only these travel (short load)
        if not cartons:
            unlabelled.append(ln)
            continue
        if len(cartons) != (ln.cases or 0):
            raise BusinessError(f"Invoice {ln.invoice.invoice_no}: {len(cartons)} cartons labelled, gatepass says {ln.cases}")
        key = ln.consignment_no or 0
        owners = allocs.get(ln.id) or []
        for k, c in enumerate(cartons, 1):
            per_cons[key] = per_cons.get(key, 0) + 1
            c.slip_id, c.line_id = slip.id, ln.id
            c.seq_in_consignment, c.consignment_total = per_cons[key], cons_total[key]
            c.allocation_id = owners[k - 1] if k <= len(owners) else None
            bound += 1
        for ex in db.scalars(select(DispatchException).where(DispatchException.invoice_id == ln.invoice_id,
                                                             DispatchException.slip_id.is_(None))):
            ex.slip_id = slip.id
    slip.case_control = "REQUIRED"
    db.flush()
    if bound:
        audit.log(db, user, "CASES_BOUND", MODULE, record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no,
                  details={"cases": bound})
    return bound + (generate(db, user, slip, lines=unlabelled) if unlabelled else 0)


def release_for_slip(db: Session, slip: DispatchSlip) -> int:
    """Gatepass voided: cartons labelled before it go back to Ready to Load (their labels stay valid); cartons made with
    the gatepass are voided as before."""
    from app.models import DispatchException
    freed = list(db.scalars(select(DispatchCase).where(
        DispatchCase.slip_id == slip.id, DispatchCase.label_first.is_(True),
        DispatchCase.status.notin_([CaseStatus.VOID, CaseStatus.DISPATCHED]))))
    per_inv: dict[int, int] = {}
    for c in freed:
        per_inv[c.invoice_id] = per_inv.get(c.invoice_id, 0) + 1
    for c in freed:
        c.slip_id = c.line_id = c.allocation_id = None
        c.loading_id = None  # v1.9: the loading it was scanned onto is over; scan it onto a new one
        c.seq_in_consignment, c.consignment_total = c.seq_in_invoice, per_inv[c.invoice_id]
        if c.status in (CaseStatus.SCANNED, CaseStatus.MISSING):
            c.status = CaseStatus.LABELLED
    n = len(freed)
    for ex in db.scalars(select(DispatchException).where(DispatchException.slip_id == slip.id,
                                                         DispatchException.kind == "BOX_COUNT")):
        ex.slip_id = None
    db.flush()  # the session does not autoflush: the freed cartons must not be voided below
    return n + void_for_slip(db, slip)


def convert_legacy(db: Session, user: User, slip: DispatchSlip) -> int:
    """A gatepass made before case labels were mandatory (LEGACY) that is still at the depot gets its case labels now:
    one barcode per carton still to leave. Nothing else about the gatepass changes; its labels are then printed and the
    gate staff scan them like any other gatepass."""
    if not user.can("case.print"):
        raise BusinessError("You are not authorised to make case labels")
    if slip.is_void:
        raise BusinessError(f"Gatepass {slip.dispatch_no} is void - no labels")
    if slip.gate_out_at:
        raise BusinessError(f"Gatepass {slip.dispatch_no} has already gone out")
    if slip.case_control == "REQUIRED" or cases_of(db, slip, include_void=True):
        raise BusinessError(f"Gatepass {slip.dispatch_no} already has its case labels")
    open_lines = [ln for ln in slip.lines if (ln.cases or 0) > 0 and ln.invoice is not None
                  and ln.invoice.status not in ("DISPATCHED", "CANCELLED")]
    n = generate(db, user, slip, lines=open_lines, action="CASES_GENERATED_LEGACY",
                 reason="Gatepass made before case labels were mandatory")
    if not n:
        raise BusinessError(f"Gatepass {slip.dispatch_no} has no cases to label - void it and make it again")
    return n


def void_for_slip(db: Session, slip: DispatchSlip) -> int:
    return _void(db, select(DispatchCase).where(DispatchCase.slip_id == slip.id))


def void_for_invoice(db: Session, slip_id: int | None, invoice_id: int) -> int:
    stmt = select(DispatchCase).where(DispatchCase.invoice_id == invoice_id)
    if slip_id:
        stmt = stmt.where(DispatchCase.slip_id == slip_id)
    return _void(db, stmt)


def _void(db: Session, stmt) -> int:
    n = 0
    for c in db.scalars(stmt.where(DispatchCase.status != CaseStatus.VOID, DispatchCase.status != CaseStatus.DISPATCHED)):
        c.status = CaseStatus.VOID
        c.voided_at = utcnow()
        n += 1
    return n


# ----------------------------------------------------------------------------- lookups
def find_case(db: Session, code: str) -> DispatchCase | None:
    c = (code or "").strip()
    if not is_valid(c):
        return None
    return db.scalar(select(DispatchCase).where(DispatchCase.case_code == c))


def cases_of(db: Session, slip: DispatchSlip, *, include_void: bool = False) -> list[DispatchCase]:
    stmt = select(DispatchCase).where(DispatchCase.slip_id == slip.id)
    if not include_void:
        stmt = stmt.where(DispatchCase.status != CaseStatus.VOID)
    return list(db.scalars(stmt.order_by(DispatchCase.id)))


def counts(db: Session, slip: DispatchSlip) -> dict[str, int]:
    out = {s: 0 for s in CaseStatus.LABELS}
    for st, n in db.execute(select(DispatchCase.status, func.count()).where(DispatchCase.slip_id == slip.id)
                            .group_by(DispatchCase.status)):
        out[st] = n
    return out


# ----------------------------------------------------------------------------- printing (printed / failed confirmation)
def record_print(db: Session, user: User, slip: DispatchSlip, case_ids: list[int], *, result: str,
                 reason: str | None = None, output: str = "THERMAL") -> int:
    """The operator confirms what came out of the printer. PRINTED labels the cases; FAILED is logged and the cases stay
    unlabelled (print them again - same code). Printing cases that were already labelled is a REPRINT: it needs
    `case.reprint` and a reason, and is audited."""
    if slip.is_void:
        raise BusinessError(f"Gatepass {slip.dispatch_no} is void - no labels")
    if result not in ("PRINTED", "FAILED"):
        raise BusinessError("Say whether the labels were printed or failed")
    cases = [c for c in cases_of(db, slip) if c.id in set(case_ids)]
    if not cases:
        raise BusinessError("No cases selected")
    reprint = any(c.status != CaseStatus.LABEL_PENDING for c in cases)
    if reprint:
        if not user.can("case.reprint"):
            raise BusinessError("You are not authorised to reprint case labels")
        # v1.8.10 (owner): a reprint asks no reason - it is still logged as a reprint and audited
    elif not user.can("case.print"):
        raise BusinessError("You are not authorised to print case labels")
    batch = (db.scalar(select(func.max(LabelPrintLog.batch_no)).where(LabelPrintLog.slip_id == slip.id)) or 0) + 1
    for c in cases:
        db.add(LabelPrintLog(slip_id=slip.id, batch_no=batch, case_id=c.id, is_reprint=reprint,
                             reason=(reason or "").strip() or None, output=output, status=result,
                             printed_by_id=user.id))
        if result == "PRINTED" and c.status == CaseStatus.LABEL_PENDING:
            c.status = CaseStatus.LABELLED
    audit.log(db, user, "LABELS_REPRINTED" if reprint else ("LABELS_PRINTED" if result == "PRINTED" else "LABELS_FAILED"),
              MODULE, record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no, reason=reason,
              details={"batch": batch, "cases": len(cases), "result": result})
    if result == "PRINTED":
        _audit_plain_print(db, user, list({c.invoice_id: c.invoice for c in cases}.values()),
                           "PLAIN_LABELS_REPRINTED" if reprint else "PLAIN_LABELS_PRINTED",
                           record_type="DispatchSlip", record_id=slip.id)
    db.flush()
    return batch


def label_rows(db: Session, slip: DispatchSlip | None, cases: list[DispatchCase]) -> list[dict]:
    """Everything printed on one label, from the stored case + gatepass line (never recomputed). A carton of a club
    (v1.9) shows every invoice number of the club (`inv_text`) and is Plain if any invoice of the club is Plain."""
    inv_cache: dict[int, Invoice] = {}
    plain: dict[int, bool] = {}
    club: dict[int, tuple[str, bool, str]] = {}
    rows = []
    for c in cases:
        inv = inv_cache.get(c.invoice_id) or db.get(Invoice, c.invoice_id)
        inv_cache[c.invoice_id] = inv
        is_plain_row = plain[inv.id] if inv.id in plain else plain.setdefault(inv.id, is_plain(db, inv))
        text, codes = inv.invoice_no, inv.company_codes
        if c.group_id:
            if c.group_id not in club:
                members = group_invoices(db, db.get(CaseGroup, c.group_id)) or [inv]
                club[c.group_id] = (invoice_numbers_text([m.invoice_no for m in members]),
                                    any(is_plain(db, m) for m in members),
                                    ", ".join(dict.fromkeys(m.company_codes for m in members)),
                                    any(is_hindi(db, m) for m in members))
            text, grp_plain, codes, _ = club[c.group_id]
            is_plain_row = is_plain_row or grp_plain
        # v1.11.1 label style of the depot: Tulsyan / Plain top x English / Hindi words (Hindi can be switched per
        # invoice on Labels to Print; a club is Hindi if any of its invoices is). A Plain invoice stays Plain.
        style = (inv.cfa.label_style if inv.cfa else None) or "EN"
        hindi = is_hindi(db, inv) or (c.group_id is not None and club[c.group_id][3])
        cust, loc = inv.customer, inv.location
        rows.append({"case": c, "invoice": inv, "customer": cust, "location": loc,
                     "company": inv.company, "company_codes": codes, "inv_text": text, "style": style,
                     "plain": is_plain_row or style in ("PEN", "PHI"), "hindi": hindi,
                     "cust_name": (cust.name_hi or to_hindi(cust.name)) if hindi else cust.name,
                     "area_name": ((loc.name_hi or to_hindi(loc.name)) if hindi else loc.name) if loc else ""})
    return rows


# ----------------------------------------------------------------------------- gate verification (Phase 5)
SCAN_OK, SCAN_DUP = "OK", "DUPLICATE"
SCAN_MESSAGES = {
    "INVALID": "Not a CTDMS case code (misread? scan again)",
    "TRAINING": "TRAINING label - not valid for real goods",
    "UNKNOWN": "Unknown case code - do not load",
    "VOID": "VOID label - this case was cancelled",
    "WRONG_GATEPASS": "Belongs to another gatepass",
    "NOT_PLANNED": "STOP - this carton is not planned on any vehicle yet",
    "GATE_CLOSED": "Gatepass is void - the goods must not leave",
    "ALREADY_OUT": "This gatepass has already gone out",
    "NO_CASES": "This gatepass has no case labels (count it by hand)",
}


def progress(db: Session, slip: DispatchSlip) -> dict:
    """Scanned / total for the gatepass and per invoice, and the cases still missing."""
    cases = cases_of(db, slip)
    done = (CaseStatus.SCANNED, CaseStatus.DISPATCHED)
    per: dict[int, dict] = {}
    for c in cases:
        row = per.setdefault(c.invoice_id, {"invoice": c.invoice, "total": 0, "scanned": 0})
        row["total"] += 1
        row["scanned"] += c.status in done
    scanned = sum(r["scanned"] for r in per.values())
    missing = [c for c in cases if c.status not in done]
    return {"total": len(cases), "scanned": scanned, "per_invoice": list(per.values()), "missing": missing,
            "complete": bool(cases) and not missing, "exception": bool(slip.gate_exception_reason)}


def needs_conversion(slip: DispatchSlip) -> bool:
    """An open gatepass made before case labels were mandatory: its labels must be made before anything else."""
    return slip.case_control != "REQUIRED" and not slip.is_void and not slip.gate_out_at


def labels_pending(db: Session, slip: DispatchSlip) -> int:
    """Cases whose label has not been printed (and confirmed) yet; an open LEGACY gatepass has none made at all, so all
    of its cartons count."""
    if needs_conversion(slip):
        return sum((ln.cases or 0) for ln in slip.lines if ln.invoice is not None
                   and ln.invoice.status not in ("DISPATCHED", "CANCELLED")) or (slip.total_cases or 0)
    if slip.case_control != "REQUIRED":
        return 0
    return sum(1 for c in cases_of(db, slip) if c.status == CaseStatus.LABEL_PENDING)


def gate_clear(db: Session, slip: DispatchSlip) -> list[str]:
    """What still stops a gatepass from leaving (empty = cleared)."""
    if needs_conversion(slip):
        return [f"Gatepass {slip.dispatch_no} has no case labels yet - make them first (gatepass screen > Make the case "
                "labels for this gatepass)"]
    if slip.case_control != "REQUIRED":
        return []
    p = progress(db, slip)
    if p["complete"] or slip.gate_exception_reason:
        return []
    return [f"Gatepass {slip.dispatch_no}: {len(p['missing'])} of {p['total']} cases not scanned at the gate - scan "
            "them, or have an authorised person record an exception"]


def scan(db: Session, user: User, code: str, slip: DispatchSlip | None = None, *, station: str | None = None) -> dict:
    """One scan at the gate. Always recorded (case_scans); returns {result, ok, message, slip_id, case}."""
    raw = (code or "").strip()
    case = None
    result = None
    if not is_valid(raw):
        result = "INVALID"
    elif is_training(raw) and not _training():
        result = "TRAINING"
    else:
        case = find_case(db, raw)
        if case is None:
            result = "UNKNOWN"
    target = slip
    if result is None:
        if case.status == CaseStatus.VOID:
            result = "VOID"
        elif case.slip_id is None:
            result = "NOT_PLANNED"
        elif target is not None and case.slip_id != target.id:
            result = "WRONG_GATEPASS"
        else:
            target = target or db.get(DispatchSlip, case.slip_id)
            if target.is_void:
                result = "GATE_CLOSED"
            elif target.gate_out_at:
                result = "ALREADY_OUT"
            elif case.status in (CaseStatus.SCANNED, CaseStatus.DISPATCHED):
                result = SCAN_DUP
            else:
                case.status = CaseStatus.SCANNED
                target.verified_cases = (target.verified_cases or 0) + 1
                result = SCAN_OK
    db.add(CaseScan(slip_id=(target.id if target else (case.slip_id if case else None)), case_id=case.id if case else None,
                    scanned_code=raw[:60], result=result, scanned_by_id=user.id, station=station))
    db.flush()
    msg = SCAN_MESSAGES.get(result, "")
    if result == "WRONG_GATEPASS":
        other = db.get(DispatchSlip, case.slip_id)
        msg = f"Belongs to gatepass {other.dispatch_no} - not this one"
    elif result == SCAN_DUP:
        msg = "Already scanned - same case twice"
    elif result == SCAN_OK:
        msg = f"Case {case.seq_in_consignment}/{case.consignment_total} of invoice {case.invoice.invoice_no}"
    return {"result": result, "ok": result == SCAN_OK, "message": msg, "case": case,
            "slip_id": target.id if target else (case.slip_id if case else None)}


def record_exception(db: Session, user: User, slip: DispatchSlip, reason: str) -> int:
    """An authorised person lets the gatepass go with cases not scanned: reason mandatory, the cases are marked MISSING."""
    if not user.can("gate.exception"):
        raise BusinessError("You are not authorised to record a gate exception")
    if slip.is_void or slip.gate_out_at:
        raise BusinessError("This gatepass is closed")
    if len((reason or "").strip()) < 5:
        raise BusinessError("Give the reason (at least 5 characters) - it is written to the audit log")
    p = progress(db, slip)
    if not p["missing"]:
        raise BusinessError("Every case is scanned - no exception needed")
    for c in p["missing"]:
        c.status = CaseStatus.MISSING
    from app.models import DispatchException
    db.add(DispatchException(kind="GATE", slip_id=slip.id, user_id=user.id,
                             reason=f"{len(p['missing'])} of {p['total']} cartons not scanned: {reason.strip()}"))
    slip.gate_exception_reason = reason.strip()
    slip.gate_exception_by_id = user.id
    slip.gate_exception_at = utcnow()
    audit.log(db, user, "GATE_EXCEPTION", MODULE, record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no,
              reason=reason, details={"missing": [c.case_code for c in p["missing"]], "scanned": p["scanned"],
                                      "total": p["total"]})
    return len(p["missing"])


def mark_dispatched(db: Session, slip_id: int, invoice_id: int | None = None) -> None:
    stmt = select(DispatchCase).where(DispatchCase.slip_id == slip_id, DispatchCase.status == CaseStatus.SCANNED)
    if invoice_id:
        stmt = stmt.where(DispatchCase.invoice_id == invoice_id)
    for c in db.scalars(stmt):
        c.status = CaseStatus.DISPATCHED
