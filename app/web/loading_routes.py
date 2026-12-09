"""v1.9 step 2 screens: Loading (scan cartons into a vehicle while it is loaded). The gatepass is made by the existing
gatepass builder, opened with the loaded invoices."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Loading, User
from app.security.auth import csrf_protect, require
from app.services import loading_service as ls
from app.services.errors import BusinessError
from app.services.scope import visible_cfas
from app.services.utils import safe_int
from app.web.gatepass_routes import _builder
from app.web.templating import flash, get_form, redirect, render

router = APIRouter(dependencies=[Depends(csrf_protect)], include_in_schema=False)


def _state(db: Session, user: User, lo: Loading) -> dict:
    rows = ls.summary(db, lo)
    return {"rows": [{"id": r["invoice"].id, "no": r["invoice"].invoice_no, "customer": r["invoice"].customer.name,
                      "area": r["invoice"].location.name if r["invoice"].location else "",
                      "scanned": r["scanned"], "total": r["total"], "complete": r["complete"], "short": r["short"]}
                     for r in rows],
            "cartons": sum(r["scanned"] for r in rows), "banners": ls.banners(db, user, lo)}


def _list(request: Request, db: Session, user: User, odd: str | None = None):
    opens = ls.open_loadings(db, user)
    return render(request, "v18/loading_list.html", {
        "title": "Loading", "opens": opens, "cfas": visible_cfas(db, user), "counts": {lo.id: _state(db, user, lo)["cartons"] for lo in opens},
        "waiting": ls.waiting(db, user), "odd": odd})


@router.get("/loadings")
def loading_list(request: Request, db: Session = Depends(get_db), user: User = Depends(require("case.print"))):
    return _list(request, db, user)


@router.post("/loadings")
def loading_start(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                  user: User = Depends(require("case.print"))):
    try:
        lo = ls.start(db, user, form.get("vehicle_no") or "", safe_int(form.get("cfa_id")),
                      confirmed=form.get("vehicle_ok") == "1")
    except ls.OddVehicle as e:  # v1.9.10: asked again with the number kept and a "the number is right" tick
        db.rollback()
        flash(request, e.message, "warn")
        return _list(request, db, user, odd=(form.get("vehicle_no") or "").strip())
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
        return redirect("/loadings")
    db.commit()
    return redirect(f"/loadings/{lo.id}")


@router.get("/loadings/{loading_id:int}")
def loading_page(loading_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require("case.print"))):
    lo = ls.get(db, user, loading_id)
    others = ls.same_vehicle(db, user, lo) if user.can("load.plan") and lo.status == Loading.OPEN else []
    return render(request, "v18/loading.html", {
        "title": f"Loading {lo.number}", "lo": lo, "st": _state(db, user, lo), "waiting": ls.waiting(db, user),
        "others": [(o, sum(r["scanned"] for r in ls.summary(db, o))) for o in others],
        "can_plan": user.can("load.plan"), "can_short": user.can("exception.approve") and user.can("load.plan")})


@router.post("/loadings/{loading_id:int}/scan")
def loading_scan(loading_id: int, form=Depends(get_form), db: Session = Depends(get_db),
                 user: User = Depends(require("case.print"))):
    """AJAX: one carton code from the scanner gun. mode=remove takes the carton off the loading instead."""
    lo = ls.get(db, user, loading_id)
    try:
        fn = ls.remove if form.get("mode") == "remove" else ls.scan
        res = fn(db, user, lo, form.get("code") or "")
    except BusinessError as e:
        db.rollback()
        return JSONResponse({"ok": False, "result": "REFUSED", "message": e.message})
    db.commit()
    return JSONResponse({"ok": res["ok"], "result": res["result"], "message": res["message"], **_state(db, user, lo)})


@router.post("/loadings/{loading_id:int}/take-off")
def loading_take_off(loading_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                     user: User = Depends(require("case.print"))):
    lo = ls.get(db, user, loading_id)
    try:
        n = ls.take_off(db, user, lo, safe_int(form.get("invoice_id")) or 0)
        db.commit()
        flash(request, f"{n} carton(s) taken off {lo.number} - they wait to be loaded again.", "success")
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
    return redirect(f"/loadings/{lo.id}")


@router.post("/loadings/{loading_id:int}/short")
def loading_short(loading_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                  user: User = Depends(require("load.plan"))):
    lo = ls.get(db, user, loading_id)
    try:
        ls.let_go_short(db, user, lo, safe_int(form.get("invoice_id")) or 0, form.get("reason") or "")
        db.commit()
        flash(request, "The invoice goes short - the cartons left behind wait to be loaded.", "success")
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
    return redirect(f"/loadings/{lo.id}")


@router.post("/loadings/{loading_id:int}/cancel")
def loading_cancel(loading_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                   user: User = Depends(require("load.plan"))):
    lo = ls.get(db, user, loading_id)
    try:
        n = ls.cancel(db, user, lo, form.get("reason"))
        db.commit()
        flash(request, f"{lo.number} cancelled - {n} carton(s) wait to be loaded again.", "success")
    except BusinessError as e:
        db.rollback()
        flash(request, e.message, "error")
        return redirect(f"/loadings/{lo.id}")
    return redirect("/loadings")


@router.post("/loadings/{loading_id:int}/make")
def loading_make(loading_id: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                 user: User = Depends(require("load.plan"))):
    """F8: the loaded invoices open in the gatepass builder (vehicle number filled in); the gatepass is made there.
    v1.9.10: other loads of the same vehicle ticked on the loading screen go on the same gate pass."""
    lo = ls.get(db, user, loading_id)
    try:
        los = ls.with_others(db, user, lo, [i for i in (safe_int(x) for x in form.getlist("with")) if i])
        plan = ls.prepare_gatepass(db, user, los)
    except BusinessError as e:
        db.rollback()
        from app.web.gatepass_routes import _record_refusal
        _record_refusal(db, user, "LOADING_MAKE_REFUSED", "Loading", lo.id, lo.number, [e.message])
        flash(request, f"Cannot make the gate pass yet - {e.message}. Scan the missing cartons, take the invoice off, or "
                       "(Depot Manager) let it go short.", "error")
        return redirect(f"/loadings/{lo.id}")
    db.commit()
    form = {"vehicle_no": lo.vehicle_no, "loading_id": str(lo.id), "cfa_id": str(lo.cfa_id),
            "with_ids": ",".join(str(x.id) for x in los[1:]), "loaded_ids": ",".join(str(i) for i in plan["ids"]),
            "loads": " + ".join(x.number for x in los),
            **{f"cases_{i}": str(n) for i, n in plan["cases"].items()}}
    return _builder(request, db, user, ids=plan["ids"], form=form)
