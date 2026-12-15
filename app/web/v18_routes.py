"""v1.8 screens: Labels to Print (labels before any gatepass), Ready to Load, the guard's phone gate check, the signed-
gatepass photo and the dispatch exceptions log. The gatepass itself is still made by the existing gatepass builder."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    CaseGroup, CaseScan, CaseStatus, DispatchCase, DispatchException, DispatchSlip, Invoice, InvoiceStatus, User, utcnow,
)
from app.models.pawati import GaragePawati, PawatiStatus
from app.security.auth import csrf_protect, require, require_any
from app.services import audit
from app.services import case_service as cs
from app.services import settings_service as cfg
from app.services.errors import BusinessError
from app.services.scope import apply_invoice_scope, apply_slip_scope, can_see_invoice, visible_cfas
from app.services.storage import upload_dir
from app.services.utils import safe_int
from app.web.templating import flash, get_form, redirect, render, templates

router = APIRouter(dependencies=[Depends(csrf_protect)], include_in_schema=False)
OPEN = [s for s in InvoiceStatus.PRE_SLIP if s != InvoiceStatus.CANCELLED]


def _inv(db: Session, user: User, invoice_id: int) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if inv is None or not can_see_invoice(user, inv):
        raise BusinessError("Invoice not found")
    return inv


def _carton_state(db: Session, ids: list[int]) -> dict[int, dict]:
    """invoice id -> {total, pending} of its live cartons labelled before any gatepass."""
    out: dict[int, dict] = {}
    if not ids:
        return out
    for inv_id, status, n in db.execute(select(DispatchCase.invoice_id, DispatchCase.status, func.count()).where(
            DispatchCase.invoice_id.in_(ids), DispatchCase.label_first.is_(True), DispatchCase.slip_id.is_(None),
            DispatchCase.status != CaseStatus.VOID).group_by(DispatchCase.invoice_id, DispatchCase.status)):
        row = out.setdefault(inv_id, {"total": 0, "pending": 0})
        row["total"] += n
        row["pending"] += n if status == CaseStatus.LABEL_PENDING else 0
    return out


def _open_invoices(db: Session, user: User) -> list[Invoice]:
    return list(db.scalars(apply_invoice_scope(select(Invoice), user).where(Invoice.status.in_(OPEN))
                           .order_by(Invoice.invoice_date, Invoice.id).limit(500)))


# ----------------------------------------------------------------------------- Labels to Print (operator)
@router.get("/labels-desk")
def labels_desk(request: Request, db: Session = Depends(get_db), user: User = Depends(require("case.print"))):
    invs = _open_invoices(db, user)
    state = _carton_state(db, [i.id for i in invs])
    invs = [i for i in invs if not cs.is_member(db, i)]  # v1.9: a club is ONE row, under its first invoice
    clubs = {i.id: cs.active_group(db, i) for i in invs if i.case_group_id}
    todo = [i for i in invs if i.id not in state or state[i.id]["pending"]]
    done = sorted((i for i in invs if i.id in state and not state[i.id]["pending"]), key=lambda i: -i.id)
    # v1.9: labels can be reprinted until the goods leave - invoices on a gate pass that has not gone out yet
    on_gp = []
    for inv in db.scalars(apply_invoice_scope(select(Invoice), user).where(
            Invoice.status.in_([InvoiceStatus.SLIP_GENERATED, InvoiceStatus.SLIP_PRINTED]),
            Invoice.dispatch_slip_id.is_not(None)).order_by(Invoice.id.desc()).limit(300)):
        slip = inv.dispatch_slip
        if slip is None or slip.is_void or slip.gate_out_at:
            continue
        if cs.is_member(db, inv):
            continue
        pos = [k for k, c in enumerate(cs.cases_of(db, slip), 1) if c.invoice_id == inv.id]
        if pos:
            if inv.case_group_id:
                clubs[inv.id] = cs.active_group(db, inv)
            on_gp.append({"inv": inv, "slip": slip, "lo": pos[0], "hi": pos[-1], "n": len(pos)})
    plain = {i.id: cs.is_plain(db, i) for i in invs + [r["inv"] for r in on_gp]}
    gnos = {iid: cs.invoice_numbers_text([m.invoice_no for m in cs.group_invoices(db, g)])
            for iid, g in clubs.items() if g is not None}
    plain.update({iid: any(cs.is_plain(db, m) for m in cs.group_invoices(db, g)) for iid, g in clubs.items() if g is not None})
    hindi = {i.id: cs.is_hindi(db, i) for i in invs + [r["inv"] for r in on_gp]}  # v1.11.1
    hindi.update({iid: any(cs.is_hindi(db, m) for m in cs.group_invoices(db, g)) for iid, g in clubs.items() if g is not None})
    return render(request, "v18/labels_desk.html", {
        "title": "Labels to Print", "rows": todo, "done": done, "state": state, "on_gp": on_gp, "plain": plain, "hindi": hindi, "gnos": gnos, "clubs": clubs,
        "can_exception": user.can("exception.approve"), "can_reprint": user.can("case.reprint"),
        "n_all": sum(1 for i in todo if i.id in state or (i.boxes or 0) > 0)})


@router.post("/labels-desk/plain")
def labels_plain(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                 user: User = Depends(require("case.print"))):
    """v1.9: Tulsyan / Plain labels for one invoice (switch) or for the ticked ones (make Plain)."""
    want = {"1": True, "0": False}.get(form.get("plain") or "")
    ids = {safe_int(x) for x in form.getlist("ids")} | {safe_int(form.get("id"))}
    ids -= {None, 0}
    if not ids:
        flash(request, "Tick the invoices first (Space on a row).", "warn")
        return redirect("/labels-desk")
    names = []
    for iid in ids:
        inv = _inv(db, user, iid)
        cs.set_plain(db, user, inv, (not cs.is_plain(db, inv)) if want is None else want)
        names.append(f"{inv.invoice_no}: {'Plain' if inv.plain_labels else 'Tulsyan'}")
    db.commit()
    flash(request, "Labels set - " + "; ".join(sorted(names)[:10]), "success")
    return redirect("/labels-desk")


@router.post("/labels-desk/lang")
def labels_lang(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                user: User = Depends(require("case.print"))):
    """v1.11.1: English / Hindi labels for one invoice (switch) or for the ticked ones. A club switches together."""
    want = {"1": True, "0": False}.get(form.get("hindi") or "")
    ids = {safe_int(x) for x in form.getlist("ids")} | {safe_int(form.get("id"))}
    ids -= {None, 0}
    if not ids:
        flash(request, "Tick the invoices first (Space on a row).", "warn")
        return redirect("/labels-desk")
    names = []
    for iid in ids:
        inv = _inv(db, user, iid)
        g = cs.active_group(db, inv) if inv.case_group_id else None
        members = (cs.group_invoices(db, g) if g is not None else None) or [inv]
        new = (not any(cs.is_hindi(db, m) for m in members)) if want is None else want
        for m in members:
            cs.set_hindi(db, user, m, new)
        names.append(f"{inv.invoice_no}: {'Hindi' if new else 'English'}")
    db.commit()
    flash(request, "Label language set - " + "; ".join(sorted(names)[:10]), "success")
    return redirect("/labels-desk")


@router.post("/labels-desk/club")
def labels_club_form(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                     user: User = Depends(require("case.print"))):
    """v1.9: the ticked invoices of one customer share cartons: ask the carton count (one small page)."""
    ids = [i for i in dict.fromkeys(safe_int(x) for x in form.getlist("ids")) if i]
    try:
        invs = sorted((_inv(db, user, i) for i in ids), key=lambda i: (i.invoice_date, i.id))
        if len(invs) < 2:
            raise BusinessError("Tick at least 2 invoices to club")
        if len({i.customer_id for i in invs}) > 1:
            raise BusinessError("Club only invoices of one customer")
        for inv in invs:
            if cs.active_group(db, inv):
                raise BusinessError(f"Invoice {inv.invoice_no} is already clubbed - un-club it first")
    except BusinessError as e:
        flash(request, e.message, "error")
        return redirect("/labels-desk")
    boxes = [i.boxes for i in invs]
    # v1.9.5: own labels already made - unprinted ones are simply dropped, printed ones need a reason
    own = {i.id: cs.label_first_cartons(db, i.id) for i in invs}
    printed = [i.invoice_no for i in invs if any(c.status != CaseStatus.LABEL_PENDING for c in own[i.id])]
    unprinted = [i.invoice_no for i in invs if own[i.id] and i.invoice_no not in printed]
    return render(request, "v18/club.html", {"title": "Club invoices", "invs": invs, "ids": ids,
                                             "default": sum(boxes) if all(boxes) else "",
                                             "printed": printed, "unprinted": unprinted})


@router.post("/labels-desk/club/make")
def labels_club_make(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                     user: User = Depends(require("case.print"))):
    ids = [i for i in dict.fromkeys(safe_int(x) for x in (form.get("ids") or "").split(",")) if i]
    try:
        g = cs.club_invoices(db, user, [_inv(db, user, i) for i in ids], safe_int(form.get("count")) or 0,
                             reason=form.get("reason"))
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
        return redirect("/labels-desk")
    db.commit()
    return redirect(f"/labels-desk/{g.lead_invoice_id}/print")


@router.post("/labels-desk/unclub")
def labels_unclub(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                  user: User = Depends(require("case.print"))):
    g = db.get(CaseGroup, safe_int(form.get("id")) or 0)
    if g is None:
        flash(request, "Club not found.", "error")
        return redirect("/labels-desk")
    _inv(db, user, g.lead_invoice_id)
    try:
        n = cs.unclub(db, user, g)
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
        return redirect("/labels-desk")
    db.commit()
    flash(request, f"Club undone: {n} carton label(s) are now void - label the invoices again on their own.", "success")
    return redirect("/labels-desk")


@router.post("/labels-desk/print-all")
def labels_print_all(request: Request, db: Session = Depends(get_db), user: User = Depends(require("case.print"))):
    """v1.9: labels for every invoice still to print, at the invoice's own carton count, on one print run."""
    invs = _open_invoices(db, user)
    state = _carton_state(db, [i.id for i in invs])
    skipped = []
    for inv in invs:
        if cs.is_member(db, inv):
            continue  # a club's labels are made once, under its first invoice
        if inv.id in state:
            continue  # already made (maybe not confirmed yet): printed again in the same run
        if not (inv.boxes or 0) > 0:
            skipped.append(inv.invoice_no)
            continue
        try:
            with db.begin_nested():
                cs.label_invoice(db, user, inv, inv.boxes)
        except BusinessError:
            skipped.append(inv.invoice_no)
    db.commit()
    if skipped:
        flash(request, f"No carton count on the invoice - type it in the list: {', '.join(skipped[:10])}", "warn")
    return redirect("/labels-desk/all/print")


def _print_page(request: Request, db: Session, user: User, invs: list[Invoice], action: str):
    rows, totals = [], {}
    for inv in invs:
        cartons = cs.label_first_cartons(db, inv.id)
        totals[inv.id] = len(cartons)
        rows += cs.label_rows(db, None, cartons)
    return templates.TemplateResponse(request, "v18/labels_invoice.html", {
        "request": request, "invs": invs, "rows": rows, "totals": totals, "action": action,
        "reprint": len(invs) == 1 and all(r["case"].status != CaseStatus.LABEL_PENDING for r in rows),
        "org": cfg.get(db, "org.name"), "logo": cfg.get(db, "org.logo_url"), "today": datetime.now(),
        "w": cfg.get(db, "labels.width_mm") or 100, "h": cfg.get(db, "labels.height_mm") or 100,
        "csrf": request.session.get("csrf", ""), "can_reprint": user.can("case.reprint")})


@router.get("/labels-desk/all/print")
def labels_all_print(request: Request, db: Session = Depends(get_db), user: User = Depends(require("case.print"))):
    invs = _open_invoices(db, user)
    state = _carton_state(db, [i.id for i in invs])
    waiting = [i for i in invs if state.get(i.id, {}).get("pending")]
    if not waiting:
        flash(request, "No labels are waiting to be printed.", "info")
        return redirect("/labels-desk")
    return _print_page(request, db, user, waiting, "/labels-desk/all/confirm")


@router.post("/labels-desk/all/confirm")
def labels_all_confirm(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                       user: User = Depends(require("case.print"))):
    result = form.get("result") or ""
    n = 0
    for iid in {safe_int(x) for x in (form.get("ids") or "").split(",")} - {None, 0}:
        inv = _inv(db, user, iid)
        if any(c.status == CaseStatus.LABEL_PENDING for c in cs.label_first_cartons(db, inv.id)):
            cs.record_invoice_print(db, user, inv, result=result)
            n += 1
    db.commit()
    flash(request, f"{n} invoice(s): labels {'printed - stick them on the cartons' if result == 'PRINTED' else 'FAILED - print again'}.",
          "success" if result == "PRINTED" else "warn")
    return redirect("/labels-desk")


@router.post("/labels-desk/{invoice_id:int}")
def labels_make(invoice_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                user: User = Depends(require("case.print"))):
    inv = _inv(db, user, invoice_id)
    try:
        cs.label_invoice(db, user, inv, safe_int(form.get("count")) or 0, form.get("reason"))
    except BusinessError as e:
        db.rollback()
        flash(request, f"Invoice {inv.invoice_no}: {e.message}", "error")
        return redirect("/labels-desk")
    db.commit()
    return redirect(f"/labels-desk/{inv.id}/print")


@router.get("/labels-desk/{invoice_id:int}/print")
def labels_print(invoice_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require("case.print"))):
    inv = _inv(db, user, invoice_id)
    if not cs.label_first_cartons(db, inv.id):
        raise BusinessError(f"Invoice {inv.invoice_no} has no labels waiting - make them at Labels to Print")
    return _print_page(request, db, user, [inv], f"/labels-desk/{inv.id}/confirm")


@router.post("/labels-desk/{invoice_id:int}/confirm")
def labels_confirm(invoice_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                   user: User = Depends(require("case.print"))):
    inv = _inv(db, user, invoice_id)
    result = form.get("result") or ""
    cs.record_invoice_print(db, user, inv, result=result, reason=form.get("reason"))
    db.commit()
    flash(request, f"Invoice {inv.invoice_no}: labels {'printed - stick them on the cartons' if result == 'PRINTED' else 'FAILED - print again'}.",
          "success" if result == "PRINTED" else "warn")
    return redirect("/labels-desk")


# ----------------------------------------------------------------------------- Ready to Load (Depot Manager)
@router.get("/ready-to-load")
def ready_to_load(request: Request, db: Session = Depends(get_db), user: User = Depends(require("dispatch.view"))):
    from app.web.load_plan_routes import open_plan_invoice_ids
    held = open_plan_invoice_ids(db)  # already in a saved vehicle plan: made from Planned Loads
    invs = [i for i in _open_invoices(db, user) if i.id not in held]
    loading = cs.open_loading_of(db, [i.id for i in invs])  # v1.9: being loaded - the gate pass comes from Loading
    invs = [i for i in invs if i.id not in loading]
    state = _carton_state(db, [i.id for i in invs])
    ready = [i for i in invs if i.id in state and not state[i.id]["pending"]]
    groups: OrderedDict = OrderedDict()
    for i in sorted(ready, key=lambda x: ((x.location.name if x.location else ""), x.invoice_date, x.id)):
        groups.setdefault(i.location.name if i.location else "No area", []).append(i)
    totals = {a: sum(state[i.id]["total"] for i in invs) for a, invs in groups.items()}
    gnos = {i.id: cs.invoice_numbers_text([m.invoice_no for m in cs.group_invoices(db, g)])
            for i in ready if i.case_group_id for g in [cs.active_group(db, i)] if g is not None}
    return render(request, "v18/ready_to_load.html", {"title": "Ready to Load", "groups": groups, "state": state,
                                                       "gnos": gnos,
                                                       "totals": totals,
                                                       "can_plan": user.can("load.plan")})


# ----------------------------------------------------------------------------- guard's phone gate check
@router.get("/gate/phone")
def gate_phone(request: Request, user: User = Depends(require("gate.scan"))):
    return render(request, "v18/gate_phone.html", {"title": "Check gatepass"})


def _slip_state(db: Session, slip: DispatchSlip) -> dict:
    p = cs.progress(db, slip)
    pawatis = list(db.scalars(select(GaragePawati).where(GaragePawati.slip_id == slip.id,
                                                         GaragePawati.status != PawatiStatus.CANCELLED)))
    seen = {code for (code,) in db.execute(select(CaseScan.scanned_code).where(CaseScan.slip_id == slip.id,
                                                                                CaseScan.result == "PAWATI_OK"))}
    exceptions = list(db.scalars(select(DispatchException).where(DispatchException.slip_id == slip.id)))
    return {"slip_id": slip.id, "dispatch_no": slip.dispatch_no, "vehicle": slip.vehicle_no or "",
            "scanned": p["scanned"], "total": p["total"], "complete": p["complete"], "gone_out": bool(slip.gate_out_at),
            "void": slip.is_void,
            "pawatis": [{"code": f"PW{w.id}", "no": w.pawati_no, "garage": w.transporter.name if w.transporter else "",
                         "done": f"PW{w.id}" in seen} for w in pawatis],
            "exceptions": [{"kind": e.label, "reason": e.reason} for e in exceptions],
            "photo": bool(slip.signature_photo)}


@router.post("/gate/phone/open")
def gate_phone_open(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                    user: User = Depends(require("gate.scan"))):
    code = (form.get("code") or "").strip()
    slip = db.scalar(apply_slip_scope(select(DispatchSlip), user).where(func.upper(DispatchSlip.dispatch_no) == code.upper())) \
        if code else None
    if slip is None:
        return JSONResponse({"ok": False, "message": "Not a gatepass of this depot - scan the gatepass barcode"})
    if slip.is_void:
        return JSONResponse({"ok": False, "message": f"Gatepass {slip.dispatch_no} is VOID - the goods must not leave"})
    return JSONResponse({"ok": True, **_slip_state(db, slip)})


@router.post("/gate/phone/pawati")
def gate_phone_pawati(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                      user: User = Depends(require("gate.scan"))):
    slip = db.scalar(apply_slip_scope(select(DispatchSlip), user).where(DispatchSlip.id == safe_int(form.get("slip_id"))))
    if slip is None:
        return JSONResponse({"ok": False, "message": "Scan the gatepass first"})
    code = (form.get("code") or "").strip().upper()
    ok = any(w["code"] == code for w in _slip_state(db, slip)["pawatis"])
    db.add(CaseScan(slip_id=slip.id, scanned_code=code[:60], result="PAWATI_OK" if ok else "PAWATI_WRONG",
                    scanned_by_id=user.id, station="phone"))
    db.commit()
    return JSONResponse({"ok": ok, "message": "Garage Pawati OK" if ok else "STOP - this Pawati is not for this gatepass",
                         **_slip_state(db, slip)})


@router.post("/gate/phone/photo")
async def gate_phone_photo(request: Request, photo: UploadFile = File(...), db: Session = Depends(get_db),
                           user: User = Depends(require("gate.scan"))):
    form = await request.form()
    slip = db.scalar(apply_slip_scope(select(DispatchSlip), user).where(DispatchSlip.id == safe_int(form.get("slip_id"))))
    if slip is None or slip.is_void or slip.gate_out_at:
        return JSONResponse({"ok": False, "message": "Scan an open gatepass first"})
    data = await photo.read()
    if not data or len(data) > 8 * 1024 * 1024 or not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        return JSONResponse({"ok": False, "message": "Take the photo again (JPEG or PNG, under 8 MB)"})
    folder = upload_dir() / "signatures"
    folder.mkdir(parents=True, exist_ok=True)
    ext = "png" if data[:4] == b"\x89PNG" else "jpg"  # outside the f-string: Python 3.11 (server) forbids \ inside one
    name = f"{slip.id}_{utcnow():%Y%m%d%H%M%S}.{ext}"
    (folder / name).write_bytes(data)
    slip.signature_photo, slip.signature_photo_at, slip.signature_photo_by_id = f"signatures/{name}", utcnow(), user.id
    audit.log(db, user, "SIGNATURE_PHOTO", "CASE", record_type="DispatchSlip", record_id=slip.id, ref=slip.dispatch_no,
              details={"file": name, "bytes": len(data)})
    db.commit()
    return JSONResponse({"ok": True, "message": "Photo saved - now scan the gatepass to dispatch", **_slip_state(db, slip)})


@router.get("/gatepass/{slip_id:int}/signature-photo")
def signature_photo(slip_id: int, db: Session = Depends(get_db), user: User = Depends(require("dispatch.view"))):
    slip = db.scalar(apply_slip_scope(select(DispatchSlip), user).where(DispatchSlip.id == slip_id))
    if slip is None or not slip.signature_photo:
        raise BusinessError("No photo for this gatepass")
    path = (upload_dir() / slip.signature_photo).resolve()
    if upload_dir().resolve() not in path.parents or not Path(path).is_file():
        raise BusinessError("Photo file missing")
    return FileResponse(path)


# ----------------------------------------------------------------------------- exceptions log
@router.get("/dispatch-exceptions")
def exceptions_log(request: Request, db: Session = Depends(get_db), user: User = Depends(require("dispatch.view"))):
    rows = [e for e in db.scalars(select(DispatchException).order_by(DispatchException.id.desc()).limit(500))
            if (e.invoice and can_see_invoice(user, e.invoice)) or
            (e.slip and db.scalar(apply_slip_scope(select(DispatchSlip.id), user).where(DispatchSlip.id == e.slip_id)))]
    return render(request, "v18/exceptions_log.html", {"title": "Dispatch Exceptions", "rows": rows})


# ----------------------------------------------------------------------------- v1.11.1 case label style per depot
LABEL_STYLES = [("EN", "Tulsyan + English (as before)"), ("HI", "Tulsyan + Hindi"),
                ("PEN", "Plain + English"), ("PHI", "Plain + Hindi")]


@router.get("/settings/label-style")
def label_style_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require_any("admin.settings", "load.plan"))):
    return render(request, "v18/label_style.html", {"title": "Case label style", "cfas": visible_cfas(db, user),
                                                    "styles": LABEL_STYLES})


@router.post("/settings/label-style")
def label_style_save(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                     user: User = Depends(require_any("admin.settings", "load.plan"))):
    valid, n = {k for k, _ in LABEL_STYLES}, 0
    for cfa in visible_cfas(db, user):   # only depots in the user's scope: Narendra Bhaiya his own, admins any
        new = form.get(f"style_{cfa.id}")
        if new is None or new == (cfa.label_style or "EN"):
            continue
        if new not in valid:
            raise BusinessError("Unknown label style")
        audit.log(db, user, "LABEL_STYLE_CHANGED", "DISPATCH", record_type="CFA", record_id=cfa.id, ref=cfa.code,
                  field="label_style", old=cfa.label_style or "EN", new=new)
        cfa.label_style = new
        n += 1
    db.commit()
    flash(request, f"Case label style changed for {n} depot(s)." if n else "No changes.", "success" if n else "info")
    return redirect("/settings/label-style")
