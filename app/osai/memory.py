"""Junior 2.0, phase 0.1 + 0.2 - the warehouse brain's memory (cases) and what worked (signals).

* Every answered question becomes a case: the question and answer with NEUTRAL stand-ins (<CUSTOMER>, <AMOUNT> - never
  a real name, never a per-chat token), the screen, the look-ups used, the time taken, and a score from the signals.
* Signals: the person's buttons (helped / did not help / "Isse ho gaya" / a correction) and silent ones (the same question
  asked again within 2 minutes, the panel closed straight after the answer, guided steps followed to "Ho gaya").
* Only APPROVED cases (the owner said yes on the Junior admin page) are ever shown to the AI, as worked examples.
  Nothing unapproved is used (owner's decision 7, 13 Dec 2026).
* The handbook is no longer sent whole: the short parts always, plus the long parts that match the question.

Search is plain word overlap in Python (both scripts compared by consonant sounds), so it is free, private, and the same
on SQLite and PostgreSQL. shortcut: scores every approved case in Python; move to a database text index past ~20,000 cases.
"""
from __future__ import annotations

import math
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import or_, select

from app.models.base import utcnow
from app.osai.translit import DEVANAGARI, latin, skeleton

HANDBOOK = Path(__file__).with_name("handbook.md")
SHORT_PART = 700           # handbook parts up to this size always go; longer ones only when they match
LONG_PARTS = 2             # at most this many long parts per question
REASK_SECONDS = 120
CLOSED_SECONDS = 15

# What each signal is worth. A case needs score >= 2 and no "bad" signal to be offered for approval.
SIGNALS = {"helped": 2, "done": 2, "unsolved": -2, "corrected": -2, "reasked": -1, "closed": -1}

_STOP = {"kya", "hai", "hain", "the", "tha", "thi", "and", "aur", "kitne", "kitna", "kitni", "kaise", "karo", "kare",
         "please", "mujhe", "mera", "meri", "abhi", "wala", "wale", "vala", "vale", "ko", "se", "me", "mein", "ka", "ki",
         "ke", "for", "what", "how", "many", "much", "this", "that", "with", "from", "are", "was", "were", "you", "can",
         "kar", "do", "de", "dena", "batao", "bata", "bolo", "tell", "show", "give", "kis", "kab", "kahan", "kyu", "kyun"}
NEUTRAL = re.compile(r"\b(CUSTOMER|TRANSPORTER|PRINCIPAL|AUTO|PERSON|AMOUNT|PHONE|GSTIN)_\d+\b")


def neutral(text: str) -> str:
    """Per-chat stand-ins (CUSTOMER_5) -> <CUSTOMER>: CUSTOMER_5 means a different customer in the next chat."""
    return NEUTRAL.sub(lambda m: f"<{m.group(1)}>", text or "")


def words(text: str) -> set[str]:
    """Comparable word sounds: Hindi script read in English letters, then consonant skeletons ("एक्सेप्सनस" ~ "exceptions")."""
    t = latin(text) if DEVANAGARI.search(text or "") else (text or "")
    out = set()
    for w in re.findall(r"[a-z0-9]{3,}", t.lower()):
        if w in _STOP:
            continue
        s = skeleton(w) if not w.isdigit() else w
        if len(s) >= 2:
            out.add(s)
    return out


# ----------------------------------------------------------------------------------------- the handbook, in parts
@lru_cache(maxsize=4)
def _parts(stamp: float) -> list[tuple[str, str, frozenset]]:
    try:
        text = HANDBOOK.read_text(encoding="utf-8")
    except OSError:
        return []
    chunks = re.split(r"\n(?=## )", text)
    return [(c.split("\n", 1)[0].lstrip("# ").strip(), c.strip(), frozenset(words(c))) for c in chunks if c.strip()]


def handbook_parts() -> list[tuple[str, str, frozenset]]:
    try:
        stamp = HANDBOOK.stat().st_mtime
    except OSError:
        stamp = 0.0
    return _parts(stamp)


def handbook_for(question: str, screen: dict | None = None) -> str:
    """The short handbook parts always; of the long ones only those that match the question / screen (best first)."""
    screen = screen or {}
    q = words(" ".join([question or "", str(screen.get("title") or ""), str(screen.get("path") or "").replace("/", " ")]))
    parts = handbook_parts()
    if not parts:
        return ""
    n = len(parts)
    df = {}
    for _t, _c, ws in parts:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    keep, long_ = [], []
    for i, (title, chunk, ws) in enumerate(parts):
        if len(chunk) <= SHORT_PART or i == 0:
            keep.append(i)
        else:
            score = sum(math.log(1 + n / df[w]) for w in q & ws)
            long_.append((score, i))
    picked = [i for s, i in sorted(long_, reverse=True)[:LONG_PARTS] if s > 0]
    left = [parts[i][0] for s, i in long_ if i not in picked]
    out = [parts[i][1] for i in sorted(keep + picked)]
    if left:
        out.append("(Other handbook parts, not shown this time: " + "; ".join(left) + ". If the question needs them, "
                   "answer from the tools and the menus, or ask one short question back.)")
    return "\n\n".join(out)


# ----------------------------------------------------------------------------------------------- cases (memory)
def save_case(db, user, *, agent: str, screen: str, question: str, answer: str, tools: list, ms: int, tokens_in: int,
              question_id: int, answer_id: int):
    from app import __version__
    from app.models import OsaiCase
    cfa_ids = sorted(c.id for c in (user.cfas or [])) if not user.all_cfas else []
    c = OsaiCase(agent=agent, user_id=user.id, cfa_id=cfa_ids[0] if len(cfa_ids) == 1 else None, screen=screen[:200],
                 question=neutral(question)[:2000], answer=neutral(answer)[:4000], tools=tools[:12], duration_ms=ms,
                 tokens_in=tokens_in, question_id=question_id, answer_id=answer_id, version=__version__)
    db.add(c)
    db.flush()
    return c


def signal(db, case, name: str, text: str | None = None) -> None:
    """Add one signal to a case (each kind counts once) and re-score it."""
    if case is None or name not in SIGNALS:
        return
    sig = list(case.signals or [])
    if name not in sig:
        sig.append(name)
    case.signals = sig
    case.score = sum(SIGNALS[s] for s in sig)
    if name == "corrected" and text:
        case.correction = neutral(text)[:2000]


def case_of_answer(db, answer_id: int):
    from app.models import OsaiCase
    return db.scalar(select(OsaiCase).where(OsaiCase.answer_id == answer_id)) if answer_id else None


def reasked(db, user, conversation_id: int, question: str):
    """The same person asked nearly the same thing within 2 minutes: the last answer did not help. Returns that case."""
    from app.models import OsaiCase
    last = db.scalar(select(OsaiCase).where(OsaiCase.user_id == user.id, OsaiCase.created_at >= utcnow() - timedelta(
        seconds=REASK_SECONDS)).order_by(OsaiCase.id.desc()))
    if last is None:
        return None
    a, b = words(question), words(last.question)
    if not a or not b or len(a & b) / max(1, min(len(a), len(b))) < 0.6:
        return None
    signal(db, last, "reasked")
    return last


def approved_examples(db, user, agent: str, question: str, screen: dict | None = None, limit: int = 3) -> list:
    """The approved cases that best match this question, in this person's scope (all CTDMS, or his depot)."""
    from app.models import OsaiCase
    stmt = select(OsaiCase).where(OsaiCase.agent == agent, OsaiCase.status == OsaiCase.APPROVED)
    if not user.all_cfas:
        stmt = stmt.where(or_(OsaiCase.cfa_id.is_(None), OsaiCase.cfa_id.in_([c.id for c in user.cfas] or [0])))
    q = words(question)
    if not q:
        return []
    path = str((screen or {}).get("path") or "")
    scored = []
    for c in db.scalars(stmt.order_by(OsaiCase.id.desc()).limit(5000)):
        ws = words(c.question)
        hit = len(q & ws) / max(1, len(q | ws))
        if path and c.screen == path:
            hit += 0.05
        if hit >= 0.34:
            scored.append((hit, c.id, c))
    return [c for _h, _i, c in sorted(scored, reverse=True)[:limit]]


def examples_text(cases: list) -> str:
    if not cases:
        return ""
    lines = ["PAST CASES THE OWNER APPROVED (worked examples: follow how they were solved and which look-ups were "
             "used; their numbers are OLD - always look up fresh numbers; <CUSTOMER> etc. stand for some name):"]
    for c in cases:
        looked = ", ".join(t.get("name", "?") for t in (c.tools or []) if isinstance(t, dict)) or "none"
        lines.append(f"Q: {c.question}\nLOOK-UPS: {looked}\nA: {c.correction or c.answer}")
    return "\n\n".join(lines)
