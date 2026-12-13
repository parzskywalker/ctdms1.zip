"""v1.10 (AI agent) - OSAI Helper: the panel's addresses and the OSAI admin pages.

/osai/status, /osai/ask, /osai/feedback, /osai/fact, /osai/mask-terms - the side panel (ai.use)
/osai/log                                                          - the action log (staff own, managers depot, owners all)
/osai                                                              - settings, AI test, models, cost, memory (ai.admin)
"""
from __future__ import annotations

import json
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Company, Customer, OsaiAction, OsaiCase, OsaiConversation, OsaiFact, OutsideAuto, Transporter, User
from app.models.base import utcnow
from app.osai import agent
from app.osai import memory
from app.osai import proposals as osai_proposals
from app.osai import models as model_cfg
from app.osai.log import can_view, cost_table, record
from app.osai.profiles import PROFILES
from app.osai.providers import GeminiProvider, ProviderError
from app.osai.privacy import Standins
from app.osai.registry import OWNER, REGISTRY, level_of
from app.security.auth import csrf_protect, require
from app.services import audit
from app.services.errors import BusinessError
from app.services import settings_service as cfg
from app.services.scope import visible_customers
from app.services.utils import safe_int, to_local
from app.web.templating import flash, get_form, redirect, render

router = APIRouter(dependencies=[Depends(csrf_protect)], include_in_schema=False)


# ----------------------------------------------------------------------------- the side panel
@router.get("/osai/status")
def osai_status(db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    s = agent.status(db, user)
    return JSONResponse({k: s[k] for k in ("enabled", "level", "screenshot")})


@router.post("/osai/ask")
def osai_ask(form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    try:
        screen = json.loads(form.get("screen") or "{}")
    except ValueError:
        screen = {}
    pic = form.get("picture") or None
    if pic and (not pic.startswith("data:image/") or len(pic) > 3_000_000):
        pic = None
    kw = dict(picture=pic, picture_text=form.get("picture_text") or "", conversation_id=safe_int(form.get("conversation_id")))
    screen = screen if isinstance(screen, dict) else {}
    if form.get("stream") != "1":
        res = agent.ask(db, user, form.get("question") or "", screen, **kw)
        db.commit()
        return JSONResponse(res)
    return StreamingResponse(_stream(db, user, form.get("question") or "", screen, kw), media_type="application/x-ndjson")


def _stream(db, user, question, screen, kw):
    """v1.11: the answer as lines of JSON - each step the moment it happens ('Exceptions dekh raha hoon'), then the
    answer. The work runs in one thread that alone uses the request's database session."""
    import queue
    import threading
    q = queue.Queue()

    def work():
        try:
            res = agent.ask(db, user, question, screen, progress=q.put, **kw)
            db.commit()
        except Exception as e:  # noqa: BLE001 - the panel must get an answer, never hang
            db.rollback()
            res = {"ok": False, "status": "ERROR", "answer": f"Kuch gadbad hui ({type(e).__name__}). Dobara poochiye."}
        q.put({"done": True, **res})

    threading.Thread(target=work, daemon=True).start()
    while True:
        item = q.get()
        yield json.dumps(item, ensure_ascii=False, default=str) + "\n"
        if item.get("done"):
            break


@router.post("/osai/feedback")
def osai_feedback(form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    a = db.get(OsaiAction, safe_int(form.get("action_id")) or 0)
    if a is None or a.user_id != user.id:
        raise HTTPException(404)
    sig = form.get("signal") or ("helped" if form.get("helped") == "1" else "unsolved")
    if sig not in memory.SIGNALS:
        raise HTTPException(400)
    text = (form.get("text") or "").strip()[:1000]
    if sig == "corrected" and not text:
        raise HTTPException(400)
    if text:                                   # a correction is kept masked, like everything Junior remembers
        conv = db.get(OsaiConversation, a.conversation_id) if a.conversation_id else None
        text = Standins(conv.standins if conv else {}).load_names(db, user).mask_text(text)
    memory.signal(db, memory.case_of_answer(db, a.id), sig, text)
    record(db, user, "FEEDBACK", agent=a.agent, conversation_id=a.conversation_id, ref_id=a.id, flags=[sig],
           text={"helped": "helped", "unsolved": "did not help", "done": "isse ho gaya", "closed": "panel closed",
                 "corrected": "correction: " + text}.get(sig, sig))
    db.commit()
    return JSONResponse({"ok": True})


@router.post("/osai/fact")
def osai_fact(form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    a = db.get(OsaiAction, safe_int(form.get("action_id")) or 0)
    fact = (form.get("fact") or "").strip()[:300]
    if a is None or a.user_id != user.id or not fact:
        raise HTTPException(404)
    if form.get("confirm") == "1":             # decision 7: a fact from staff waits, switched off, for the owner's yes
        db.add(OsaiFact(fact=fact, agent=a.agent, created_by_id=user.id, is_active=level_of(user) == OWNER))
    record(db, user, "FACT", agent=a.agent, conversation_id=a.conversation_id, ref_id=a.id, trust="suggest",
           text=fact, status="OK" if form.get("confirm") == "1" else "REFUSED")
    db.commit()
    return JSONResponse({"ok": True})


# ----------------------------------------------------------------------------- v1.10.2: drafts the helper prepared
@router.post("/osai/proposals/{pid}/submit")
def osai_proposal_submit(pid: int, form=Depends(get_form), db: Session = Depends(get_db),
                         user: User = Depends(require("ai.use"))):
    """The person checked the card and sends it to Approvals (a plain button - the AI cannot press it)."""
    try:
        osai_proposals.submit(db, user, pid, form.get("mobile"))
    except BusinessError as e:
        db.rollback()
        return JSONResponse({"ok": False, "message": str(e)})
    db.commit()
    return JSONResponse({"ok": True, "message": "Approval ke liye bhej diya - Approvals mein dikhega.",
                         "can_approve": user.can("ai.approve"), "url": "/approvals"})


@router.post("/osai/proposals/{pid}/cancel")
def osai_proposal_cancel(pid: int, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    try:
        osai_proposals.cancel(db, user, pid)
    except BusinessError as e:
        db.rollback()
        return JSONResponse({"ok": False, "message": str(e)})
    db.commit()
    return JSONResponse({"ok": True, "message": "Hata diya."})


@router.post("/osai/proposals/{pid}/decide")
def osai_proposal_decide(pid: int, request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                         user: User = Depends(require("ai.approve"))):
    note = (form.get("note") or "").strip()
    try:
        if form.get("decision") == "approve":
            p = osai_proposals.approve(db, user, pid, note)
            msg = f"Approved: {osai_proposals.card(p)['title']} - done in CTDMS."
        else:
            p = osai_proposals.reject(db, user, pid, note)
            msg = f"Rejected: {osai_proposals.card(p)['title']}."
    except BusinessError as e:
        db.rollback()
        flash(request, str(e), "error")
        return redirect("/approvals")
    db.commit()
    flash(request, msg, "success")
    return redirect("/approvals")


@router.get("/osai/mask-terms")
def osai_mask_terms(db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    """What the panel greys out in the screen picture: exactly the server's name patterns (full names, names without
    words like MEDICAL, unique first words), built only from names this person may see anyway."""
    from app.osai.privacy import Standins
    pats = {pat for pat, _kind, _name in Standins().load_names(db, user, only_visible=True).names}
    return JSONResponse(sorted(pats, key=len, reverse=True))


# ----------------------------------------------------------------------------- the action log
@router.get("/osai/log")
def osai_log(request: Request, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    qp = request.query_params
    days = min(safe_int(qp.get("days"), 7, minimum=1) or 7, 365)
    stmt = select(OsaiAction).where(OsaiAction.ts >= utcnow() - timedelta(days=days))
    if qp.get("kind"):
        stmt = stmt.where(OsaiAction.kind == qp.get("kind"))
    if qp.get("user"):
        stmt = stmt.where(OsaiAction.username == qp.get("user"))
    if qp.get("conv"):
        stmt = stmt.where(OsaiAction.conversation_id == safe_int(qp.get("conv")))
    q = (qp.get("q") or "").strip().lower()
    rows = [a for a in db.scalars(stmt.order_by(OsaiAction.id.desc()).limit(2000)) if can_view(user, a)]
    if q:
        rows = [a for a in rows if q in (a.text or "").lower() or q in (a.tool or "").lower()]
    if qp.get("flag"):
        rows = [a for a in rows if qp.get("flag") in (a.flags or [])]
    return render(request, "osai/log.html", {
        "title": "CTDMS Junior log", "rows": rows[:400], "days": days, "qp": qp, "to_local": to_local,
        "kinds": ["QUESTION", "ANSWER", "TOOL_CALL", "FEEDBACK", "FACT", "ERROR", "PROPOSAL", "APPROVAL"],
        "level": level_of(user)})


# ----------------------------------------------------------------------------- admin
@router.get("/osai")
def osai_admin(request: Request, db: Session = Depends(get_db), user: User = Depends(require("ai.admin"))):
    s = get_settings()
    return render(request, "osai/admin.html", {
        "title": "CTDMS Junior (AI)", "st": agent.status(db, user), "key_set": bool((s.gemini_api_key or "").strip()),
        "model": cfg.get(db, "osai.model") or model_cfg.DEFAULT_MODEL, "models": model_cfg.MODELS,
        "enabled": bool(cfg.get(db, "osai.enabled")), "shot": bool(cfg.get(db, "osai.send_screenshot")),
        "limit": cfg.get(db, "osai.daily_limit_per_user"), "cost": cost_table(db),
        "profiles": PROFILES, "registry": REGISTRY,
        "facts": list(db.scalars(select(OsaiFact).order_by(OsaiFact.is_active.desc(), OsaiFact.id.desc()))),
        "to_learn": _to_learn(db), "learnt": list(db.scalars(select(OsaiCase).where(
            OsaiCase.status == OsaiCase.APPROVED).order_by(OsaiCase.decided_at.desc()).limit(50))),
        "found_models": request.session.pop("osai_models", None)})


def _to_learn(db) -> list:
    """Cases waiting for the owner: every correction, and answers that clearly worked (score 2+, nothing bad)."""
    bad = {"unsolved", "corrected", "reasked", "closed"}
    rows = db.scalars(select(OsaiCase).where(OsaiCase.status == OsaiCase.NEW).order_by(OsaiCase.id.desc()).limit(500))
    return [c for c in rows if c.correction or (c.score >= 2 and not bad & set(c.signals or []))][:50]


@router.post("/osai/cases/{cid}/decide")
def osai_case_decide(cid: int, form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.admin"))):
    """The owner's yes / no on what Junior may learn. Only APPROVED cases are ever shown to the AI."""
    c = db.get(OsaiCase, cid)
    if c is None:
        raise HTTPException(404)
    yes = form.get("decision") == "approve"
    if form.get("correction") is not None and yes:
        c.correction = memory.neutral((form.get("correction") or "").strip())[:2000] or None
    c.status = OsaiCase.APPROVED if yes else OsaiCase.REJECTED
    c.decided_by_id, c.decided_at = user.id, utcnow()
    audit.log(db, user, "OSAI_CASE_APPROVED" if yes else "OSAI_CASE_REJECTED", "OSAI", record_type="OsaiCase",
              record_id=c.id, ref=c.question[:120])
    db.commit()
    return redirect("/osai#learn")


@router.post("/osai/settings")
def osai_settings(request: Request, form=Depends(get_form), db: Session = Depends(get_db),
                  user: User = Depends(require("ai.admin"))):
    before = {k: cfg.get(db, k) for k in ("osai.enabled", "osai.model", "osai.send_screenshot", "osai.daily_limit_per_user")}
    cfg.set_value(db, "osai.enabled", form.get("enabled") == "1", user.id)
    cfg.set_value(db, "osai.send_screenshot", form.get("screenshot") == "1", user.id)
    model = (form.get("model") or "").strip()[:80] or model_cfg.DEFAULT_MODEL
    cfg.set_value(db, "osai.model", model, user.id)
    cfg.set_value(db, "osai.daily_limit_per_user", safe_int(form.get("limit"), 200, minimum=0), user.id)
    after = {k: cfg.get(db, k) for k in before}
    audit.log_changes(db, user, "SETTING_CHANGED", "OSAI", {k: (before[k], after[k]) for k in before},
                      record_type="Setting", record_id="osai", ref="CTDMS Junior")
    db.commit()
    flash(request, "CTDMS Junior settings saved.", "success")
    return redirect("/osai")


@router.post("/osai/test")
def osai_test(request: Request, form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.admin"))):
    """One tiny question to the AI to prove the key and model work (no CTDMS data in it)."""
    prov, model = agent.provider_for(db)
    if prov is None:
        flash(request, f"Cannot test: {model}", "error")
        return redirect("/osai")
    try:
        r = prov.generate("Reply with the single word OK.", [{"role": "user", "parts": [{"text": "Test"}]}], [])
        record(db, user, "ANSWER", text=f"AI test: {r.text[:80]}", model=r.model or model, tokens_in=r.tokens_in,
               tokens_out=r.tokens_out, status="OK", flags=["test"])
        flash(request, f"The AI answered ({r.model or model}): {r.text[:60]!r}", "success")
    except ProviderError as e:
        record(db, user, "ERROR", text=f"AI test: {e.message}", model=model, status=e.kind[:12], flags=["test"])
        flash(request, f"AI test failed: {e.message}", "error")
    db.commit()
    return redirect("/osai")


@router.post("/osai/models")
def osai_models(request: Request, db: Session = Depends(get_db), user: User = Depends(require("ai.admin"))):
    key = (get_settings().gemini_api_key or "").strip()
    if not key:
        flash(request, "No Gemini key in .env yet.", "error")
        return redirect("/osai")
    try:
        request.session["osai_models"] = [m for m in GeminiProvider(key, "").list_models() if "flash" in m or "pro" in m][:40]
    except ProviderError as e:
        flash(request, f"Could not list the models: {e.message}", "error")
    return redirect("/osai")


@router.post("/osai/facts")
def osai_facts(request: Request, form=Depends(get_form), db: Session = Depends(get_db), user: User = Depends(require("ai.admin"))):
    fid = safe_int(form.get("fact_id"))
    if fid:
        f = db.get(OsaiFact, fid)
        if f:
            f.is_active = form.get("active") == "1"
            if form.get("text"):
                f.fact = form.get("text").strip()[:300]
            audit.log(db, user, "OSAI_FACT_CHANGED", "OSAI", record_type="OsaiFact", record_id=f.id, ref=f.fact[:120],
                      new="active" if f.is_active else "off")
    elif (form.get("text") or "").strip():
        f = OsaiFact(fact=form.get("text").strip()[:300], created_by_id=user.id)
        db.add(f)
        db.flush()
        audit.log(db, user, "OSAI_FACT_ADDED", "OSAI", record_type="OsaiFact", record_id=f.id, ref=f.fact[:120])
    db.commit()
    return redirect("/osai#memory")
