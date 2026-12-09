"""The action log (append-only) and AI cost, per day / user / tool."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.models import OsaiAction
from app.osai.registry import MANAGER, OWNER, level_of
from app.models.base import utcnow

ANGRY = ("bc", "mc", "bsdk", "madarchod", "behenchod", "bhenchod", "chutiya", "chutiye", "ch***ya", "saala", "sala",
         "harami", "kamina", "bakwas", "bakwaas", "bekar", "ghatiya", "useless", "stupid", "idiot", "wtf", "😡", "🤬")


def is_angry(text: str) -> bool:
    t = " " + (text or "").lower() + " "
    return any((" " + w + " ") in t or (w in t and not w.isalpha()) for w in ANGRY)


def record(db, user, kind: str, **kw) -> OsaiAction:
    a = OsaiAction(kind=kind, user_id=getattr(user, "id", None), username=getattr(user, "username", None),
                   cfa_ids=sorted(c.id for c in getattr(user, "cfas", []) or []) if user else None, **kw)
    db.add(a)
    db.flush()
    return a


def can_view(user, a: OsaiAction) -> bool:
    """Staff see their own log, managers their depots', owners everything."""
    lvl = level_of(user)
    if lvl == OWNER or user.can("ai.admin") or a.user_id == user.id:
        return True
    if lvl == MANAGER:
        return user.all_cfas or bool(set(a.cfa_ids or []) & {c.id for c in user.cfas})
    return False


def questions_today(db, user) -> int:
    since = utcnow() - timedelta(hours=24)
    return db.scalar(select(func.count(OsaiAction.id)).where(
        OsaiAction.user_id == user.id, OsaiAction.kind == "QUESTION", OsaiAction.ts >= since)) or 0


def cost_table(db, days: int = 30) -> dict:
    """Tokens and cost by day, by user and by tool (tools: how often each was used)."""
    since = utcnow() - timedelta(days=days)
    base = select(OsaiAction).where(OsaiAction.ts >= since)
    by_day, by_user, by_tool = {}, {}, {}
    tot = {"questions": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    for a in db.scalars(base):
        if a.kind == "TOOL_CALL":
            t = by_tool.setdefault(a.tool or "?", {"calls": 0, "errors": 0})
            t["calls"] += 1
            t["errors"] += 1 if a.status != "OK" else 0
        if a.kind not in ("ANSWER", "QUESTION"):
            continue
        d = a.ts.date().isoformat()
        for bucket, key in ((by_day, d), (by_user, a.username or "?")):
            b = bucket.setdefault(key, {"questions": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0})
            if a.kind == "QUESTION":
                b["questions"] += 1
            else:
                b["tokens_in"] += a.tokens_in or 0
                b["tokens_out"] += a.tokens_out or 0
                b["cost_usd"] += float(a.cost_usd or 0)
        if a.kind == "QUESTION":
            tot["questions"] += 1
        else:
            tot["tokens_in"] += a.tokens_in or 0
            tot["tokens_out"] += a.tokens_out or 0
            tot["cost_usd"] += float(a.cost_usd or 0)
    return {"by_day": dict(sorted(by_day.items(), reverse=True)), "by_user": by_user, "by_tool": by_tool, "total": tot}
