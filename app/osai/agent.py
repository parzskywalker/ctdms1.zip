"""The agent loop: a question (+ the screen) -> tools -> an answer with its sources and the steps to light up.

Every step lands in the action log: the QUESTION (real text, screen path, angry flag), each TOOL_CALL (real input,
short output), the ANSWER (real text, sources, steps, exactly what was sent to the AI - masked -, model, tokens,
cost, time) or an ERROR / BUSY / OFF. The AI only ever sees stand-ins (see privacy.py).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from sqlalchemy import func, select

from app.config import get_settings
from app.models import Invoice, OsaiConversation, OsaiFact
from app.osai import ctdms_tools  # noqa: F401  (registers the tools)
from app.osai import memory
from app.osai import models as model_cfg
from app.osai.log import is_angry, questions_today, record
from app.osai.privacy import TOKEN_RE, Standins
from app.osai.translit import DEVANAGARI, latin, same_word
from app.osai.profiles import PROFILES
from app.osai.providers import FakeProvider, GeminiProvider, ProviderError, tool_result_turn
from app.osai.registry import REGISTRY, Context, level_of, tools_for
from app.web.templating import nav_for
from app.services import settings_service as cfg
from app.models.base import utcnow
from app.services.utils import local_now, local_today

HANDBOOK = Path(__file__).with_name("handbook.md")
MAX_ROUNDS = 6
KEEP_CHUNKS = 4            # earlier questions kept for follow-ups ("aur Gudda ka?") - only question + answer + look-ups
MAX_ROWS = 20              # a tool list longer than this reaches the AI cut (the count is kept): big lists made answers slow
_test_provider = None      # tests put a FakeProvider with a script here


def handbook() -> str:
    try:
        return HANDBOOK.read_text(encoding="utf-8")
    except OSError:
        return ""


def provider_for(db):
    """(provider, model name) or (None, reason) when the helper cannot run."""
    if _test_provider is not None:
        return _test_provider, "practice"
    s = get_settings()
    name = cfg.get(db, "osai.model") or model_cfg.DEFAULT_MODEL
    if (s.osai_provider or "").lower() == "fake" or model_cfg.info(name)["provider"] == "fake":
        return FakeProvider(), "practice"
    if not (s.gemini_api_key or "").strip():
        return None, "No AI key yet (CTDMS_GEMINI_API_KEY in .env)"
    return GeminiProvider(s.gemini_api_key.strip(), name), name


def status(db, user) -> dict:
    on = bool(cfg.get(db, "osai.enabled"))
    prov, info = provider_for(db) if on else (None, "Switched off (System Settings > CTDMS Junior (AI))")
    allowed = bool(user and user.can("ai.use"))
    return {"enabled": on and prov is not None and allowed, "switched_on": on, "allowed": allowed,
            "reason": None if prov is not None else info, "model": info if prov is not None else None,
            "level": level_of(user) if user else None, "screenshot": bool(cfg.get(db, "osai.send_screenshot"))}


def _system(db, user, st: Standins, profile, question: str = "", screen: dict | None = None, examples: list | None = None) -> str:
    facts = [st.mask_text(f.fact) for f in db.scalars(select(OsaiFact).where(
        OsaiFact.is_active.is_(True), OsaiFact.agent == profile.key).order_by(OsaiFact.id))]
    first = db.scalar(select(func.min(Invoice.invoice_date)))
    from app.models import CFA
    all_depots = ", ".join(c.name for c in db.scalars(select(CFA).order_by(CFA.name)))
    depots = "all depots" if user.all_cfas else ", ".join(f"{c.code} ({c.name})" for c in user.cfas) or "none"
    parts = [profile.role, "RULES:\n- " + "\n- ".join(profile.rules),
             f"NOW: {local_now():%A %d %B %Y, %H:%M} (India time). Today = {local_today().isoformat()}. "
             f"Dates you pass to tools are YYYY-MM-DD. A date said without a year ('1 jan', '5 tarikh') means the "
             f"NEXT such date for a future change (a rate 'from 1 jan' in December = 1 January next year) and the "
             f"LAST such date for a past question.",
             f"THE PERSON: level {level_of(user)}, CTDMS role {user.role.name}, depots this login may see: {depots}. "
             f"(CTDMS has these depots: {all_depots}. For a depot not in his list say his login cannot see it - "
             f"never that it is not in CTDMS.)",
             f"DATA: CTDMS has records only from {first or 'no date yet'}; nothing before that exists. A 'which / koi / "
             f"aisa koi' question with no date said = look over ALL of it (date_from {first or 'the first date'} to today), "
             f"not only today: pass BOTH date_from and date_to.",
             "MENUS THIS PERSON CAN OPEN (send them only here; anything else needs someone else's login): "
             + "; ".join(f"{g} › {label} ({url})" for g, items in nav_for(user) for label, url, _i in items),
             "LANGUAGE: a QUESTION in Hindi script comes with READ AS (the same words in English letters). If READ AS is "
             "English words ('tel in inglish', 'biphor this'), the person is speaking ENGLISH: answer in English, Latin "
             "letters. 'in English' / 'English mein' -> English; 'Hindi script' / 'Hindi lipi' -> Devanagari; otherwise "
             "Hinglish in Latin letters. Never mix two scripts in one answer.",
             "FOLLOW-UPS: 'वह सारी', 'un sab', 'inme se', 'those', 'aur Durg ka?' mean the list of your LAST answer: repeat "
             "the same look-up (LOOKED UP in the earlier turn) with the same dates and filters, changed only as asked.",
             "FACTS CONFIRMED BY THE TEAM:\n- " + ("\n- ".join(facts) if facts else "(none yet)"),
             "CTDMS HANDBOOK (screens, steps, rules):\n" + memory.handbook_for(question, screen)]
    ex = memory.examples_text(examples or [])
    if ex:
        parts.append(ex)
    return "\n\n".join(parts)


def _conversation(db, user, conv_id, profile) -> OsaiConversation:
    conv = db.get(OsaiConversation, conv_id) if conv_id else None
    if conv is None or conv.user_id != user.id or conv.agent != profile.key:
        conv = OsaiConversation(user_id=user.id, agent=profile.key, standins={}, history=[])
        db.add(conv)
        db.flush()
    return conv


def _flat(chunks: list) -> list:
    return [c for ch in chunks for c in ch]


def _strip_images(turns: list) -> list:
    out = []
    for t in turns:
        parts = [p for p in t.get("parts", []) if "inlineData" not in p]
        out.append({**t, "parts": parts or [{"text": "(screen picture)"}]})
    return out


TOOL_WORDS = {"exceptions": "Exceptions dekh raha hoon", "refusals": "Refused scans dekh raha hoon",
              "find_invoices": "Invoices dhoondh raha hoon", "freight_summary": "Freight jod raha hoon",
              "get_rate": "Rate card dekh raha hoon", "get_gatepass": "Gate pass dekh raha hoon",
              "get_loading": "Load dekh raha hoon", "tbb_due": "TBB dekh raha hoon",
              "record_history": "History dekh raha hoon", "recent_activity": "Kaam ka record dekh raha hoon",
              "whats_on_now": "Aaj ka kaam dekh raha hoon", "show_steps": "Screen par raasta bana raha hoon",
              "offer_choices": "Options bana raha hoon", "remember_fact": "Note kar raha hoon"}


def ask(db, user, question: str, screen: dict | None = None, *, picture: str | None = None, picture_text: str = "",
        conversation_id: int | None = None, agent: str = "osai_helper", progress=None) -> dict:
    """Answer one question. Never raises for AI trouble: the reply says what happened and it is logged.
    `progress(text)` (optional) hears each step as it happens, for the live 'Exceptions dekh raha hoon...' line."""
    t_start = time.monotonic()

    def say(words: str) -> None:
        if progress is not None:
            try:
                progress({"step": words, "ms": int((time.monotonic() - t_start) * 1000)})
            except Exception:  # noqa: BLE001 - a closed screen must never break the answer
                pass

    profile = PROFILES[agent]
    question = (question or "").strip()[:2000]
    screen = screen or {}
    path = str(screen.get("path") or "")[:200]
    st0 = status(db, user)
    if not st0["allowed"]:
        return {"ok": False, "status": "REFUSED", "answer": "CTDMS Junior is not switched on for your login."}
    conv = _conversation(db, user, conversation_id, profile)
    flags = ["angry"] if is_angry(question) else []
    q = record(db, user, "QUESTION", agent=agent, conversation_id=conv.id, screen=path, text=question,
               flags=flags or None, data={"screen_title": screen.get("title"), "has_picture": bool(picture)})
    if not st0["enabled"]:
        record(db, user, "ERROR", agent=agent, conversation_id=conv.id, ref_id=q.id, status="OFF", text=st0["reason"])
        return {"ok": False, "status": "OFF", "answer": f"CTDMS Junior is off: {st0['reason'] or 'switched off'}.",
                "conversation_id": conv.id, "action_id": q.id}
    limit = int(cfg.get(db, "osai.daily_limit_per_user") or 0)
    if limit and questions_today(db, user) > limit:
        record(db, user, "ERROR", agent=agent, conversation_id=conv.id, ref_id=q.id, status="LIMIT",
               text="daily question limit")
        return {"ok": False, "status": "LIMIT", "answer": "Aaj ke sawaal poore ho gaye (daily limit). Kal phir poochiye.",
                "conversation_id": conv.id, "action_id": q.id}

    say("Soch raha hoon")
    provider, model = provider_for(db)
    st = Standins(conv.standins).load_names(db, user)
    masked_q = st.mask_text(question)
    again = memory.reasked(db, user, conv.id, memory.neutral(masked_q))   # asked again within 2 min: last answer did not help
    masked_screen = st.mask_screen(screen)
    pic_ok = bool(picture) and bool(cfg.get(db, "osai.send_screenshot"))
    pic_leaks = st.leaks(picture_text) if pic_ok else []
    if pic_leaks:
        pic_ok = False                                   # a name or amount survived the greying: no picture this time
        flags.append("picture_dropped")
    head = "QUESTION: " + masked_q
    if DEVANAGARI.search(masked_q):
        head += "\nREAD AS: " + latin(masked_q)
    if again is not None:
        head += ("\nNOTE: the person asked nearly the same thing a moment ago - your last answer did not help. Look up "
                 "again and answer differently: more exact, shorter, or ask one question back.")
        flags.append("asked_again")
    parts = [{"text": head + "\nSCREEN: " + json.dumps(masked_screen, ensure_ascii=False)}]
    if pic_ok:
        mime, _, b64 = picture.partition(";base64,")
        parts.append({"inlineData": {"mimeType": mime.replace("data:", "") or "image/jpeg", "data": b64}})
    chunks = list(conv.history or [])[-KEEP_CHUNKS:]
    turn = [{"role": "user", "parts": parts}]
    examples = memory.approved_examples(db, user, agent, question, screen)
    system = _system(db, user, st, profile, question, screen, examples)
    if examples:
        flags.append("memory_used")
    tools = tools_for(user, profile.tools)
    by_name = {t.name: t for t in tools}
    ctx = Context(db=db, user=user, today=local_today(), screen=screen)
    sources, steps, choices, pending_fact = [], [], [], None
    renamed = {}
    proposal = None
    day_jobs = []
    ask_back = {}
    tin = tout = 0
    t0 = time.monotonic()
    text, err = "", None
    rounds_ms, looked = [], []
    try:
        for _round in range(MAX_ROUNDS):
            t_r = time.monotonic()
            reply = provider.generate(system, _flat(chunks) + turn, tools)
            rounds_ms.append(int((time.monotonic() - t_r) * 1000))
            tin, tout = tin + reply.tokens_in, tout + reply.tokens_out
            if reply.content:
                turn.append(reply.content)
            if not reply.calls:
                text = reply.text
                break
            results = []
            for call in reply.calls:
                tool = by_name.get(call["name"])
                say(TOOL_WORDS.get(call["name"], "Draft bana raha hoon" if call["name"].startswith("prepare") else "Dekh raha hoon"))
                looked.append({"name": call["name"], "args": json.loads(memory.neutral(json.dumps(call.get("args") or {}, ensure_ascii=False)))})
                t_tool = time.monotonic()
                args = st.unmask_obj(call.get("args") or {})
                for tool_name, arg in (("prepare_transporter", "name"), ("prepare_invoice_fix", "to_customer")):
                    raw = (call.get("args") or {}).get(arg)
                    if call["name"] == tool_name and isinstance(raw, str):
                        typed = _as_typed(raw, question, st.real)        # a new / other name: as he typed it
                        if typed:
                            renamed[raw] = typed                         # the answer uses the same name
                            args[arg] = typed
                if tool is None:
                    res = {"error": f"no tool called {call['name']} for this person"}
                    status_ = "REFUSED"
                else:
                    known = set((tool.params.get("properties") or {}).keys())
                    args = {k: v for k, v in args.items() if k in known}
                    try:
                        with db.begin_nested():   # a failing tool rolls back only itself, never the log
                            res = tool.fn(ctx, **args) or {}
                        status_ = "OK"
                    except Exception as e:  # a tool must never break the answer
                        res, status_ = {"error": f"{type(e).__name__}: {str(e)[:200]}"}, "ERROR"
                sources += res.pop("_sources", []) if isinstance(res, dict) else []
                if isinstance(res, dict) and res.get("_steps"):
                    steps = res["_steps"]
                if isinstance(res, dict) and res.get("_choices"):
                    choices = res.pop("_choices")
                if isinstance(res, dict) and res.get("_proposal"):
                    proposal = res.pop("_proposal")
                if call["name"] == "whats_on_now" and isinstance(res, dict):
                    day_jobs = res.get("suggested_next") or []
                if isinstance(res, dict) and isinstance(res.get("choices_for_person"), dict):
                    ask_back = res["choices_for_person"]               # real names, for buttons on our screen
                if isinstance(res, dict) and res.get("_fact"):
                    pending_fact = res["_fact"]
                record(db, user, "TOOL_CALL", agent=agent, conversation_id=conv.id, ref_id=q.id, tool=call["name"],
                       trust=tool.trust if tool else None, status=status_, data={"input": args, "output": _short(res)},
                       duration_ms=int((time.monotonic() - t_tool) * 1000))
                results.append((call, _trim(st.mask_obj(res)) if isinstance(res, dict) else {"result": str(res)}))
            turn.append(tool_result_turn(results))
        else:
            flags.append("too_many_steps")       # out of rounds: answer from what the tools found, no more tools
            turn.append({"role": "user", "parts": [{"text": "Stop looking. Answer now from what you found; say what "
                                                             "you could not find."}]})
            say("Jawab likh raha hoon")
            t_r = time.monotonic()
            reply = provider.generate(system, _flat(chunks) + turn, [])
            rounds_ms.append(int((time.monotonic() - t_r) * 1000))
            tin, tout = tin + reply.tokens_in, tout + reply.tokens_out
            text = reply.text or "Is sawaal mein bahut kadam lag gaye. Thoda aasaan karke poochiye?"
    except ProviderError as e:
        err = e
    ms = int((time.monotonic() - t0) * 1000)
    sent = json.dumps(_strip_images(turn), ensure_ascii=False)[:60000]
    if err is not None:
        msg = {"BUSY": "Google ka AI abhi busy hai (ya free limit poora) - 1 minute baad phir poochiye. CTDMS normal chal raha hai.",
               "NETWORK": "AI se jud nahi pa raha (internet?). CTDMS normal chal raha hai - thodi der baad poochiye.",
               "KEY": "AI ki chaabi (key) sahi nahi hai - Administrator se kahiye.",
               "BAD": "AI ne yeh sawaal nahi liya - thoda alag shabdon mein poochiye."}.get(err.kind, err.message)
        record(db, user, "ERROR", agent=agent, conversation_id=conv.id, ref_id=q.id, status=err.kind[:12],
               text=err.message, sent=sent, model=model, duration_ms=ms, tokens_in=tin, tokens_out=tout)
        conv.standins, conv.last_at = st.table, utcnow()
        return {"ok": False, "status": err.kind, "answer": msg, "conversation_id": conv.id, "action_id": q.id}

    text, text_steps = _steps_from_text(text)
    text, text_choices = _choices_from_text(text)
    if text_choices and not choices:                     # buttons written as JSON in the answer: make them buttons
        choices = text_choices
        flags.append("choices_from_text")
    if text_steps and not steps:
        steps = REGISTRY["show_steps"].fn(ctx, steps=text_steps)["_steps"]
        flags.append("steps_from_text")
    for raw, typed in renamed.items():          # 'Shree CUSTOMER_5 Roadlines' in the answer -> the name as typed
        text = text.replace(raw, typed)
    answer, unknown = st.unmask(_clean(text))
    if unknown:
        flags.append("unknown_token")
    if not answer.strip() and steps:            # it only lit the steps: say them, never "pata nahi"
        answer = "Ye kijiye:\n" + "\n".join(f"{i}. {st_['text']}" for i, st_ in enumerate(steps[:4], 1))
        flags.append("answer_from_steps")
    if not answer.strip():
        answer = "Pata nahi - is par mere paas jawab nahi hai."
        flags.append("empty")
    steps = [{k: (st.unmask(v)[0] if isinstance(v, str) else v) for k, v in s.items()} for s in steps]
    if not choices and not steps and not day_jobs and answer.rstrip().endswith(":"):
        try:                                    # "kya aap inmein se ... :" with nothing after it: today's jobs as buttons
            day_jobs = REGISTRY["whats_on_now"].fn(ctx).get("suggested_next") or []
        except Exception:  # noqa: BLE001 - a missing list must never break the answer
            day_jobs = []
    if not choices and ask_back:              # a tool needs the person to pick (customer / invoice): those are the buttons
        choices = [{"label": n, "ask": f"Sahi customer {n} hai"} for n in ask_back.get("customers") or []][:4]
        for amb in ask_back.get("invoices") or []:
            choices += [{"label": o, "ask": f"Invoice {amb.get('invoice_no')} matlab {o}"} for o in amb.get("items") or []]
        choices = choices[:6]
        if choices:
            flags.append("auto_choices")
    if not choices and day_jobs:              # it looked up the day's work but gave no buttons: give the jobs as buttons
        choices = [{"label": j["job"] + (f" ({j['count']})" if j.get("count") else ""),
                    "ask": "Mujhe ye karna hai: " + j["job"]} for j in day_jobs[:3]]
        flags.append("auto_choices")
    choices = [{k: st.unmask(v)[0] for k, v in c.items()} for c in choices]
    if not steps:
        steps = _auto_steps(answer, screen)
        if steps:
            flags.append("auto_steps")
    fact = st.unmask(pending_fact)[0] if pending_fact else None
    a = record(db, user, "ANSWER", agent=agent, conversation_id=conv.id, ref_id=q.id, screen=path, text=answer,
               data={"sources": sources[:30], "steps": steps, "choices": choices, "proposal": proposal, "fact": fact,
                     "picture_leaks": pic_leaks[:8], "rounds_ms": rounds_ms,
                     "memory": [c.id for c in examples]}, sent=sent, model=model,
               tokens_in=tin, tokens_out=tout, cost_usd=model_cfg.cost_usd(model, tin, tout), duration_ms=ms,
               flags=flags or None)
    masked_answer = st.mask_text(answer)
    memory.save_case(db, user, agent=agent, screen=path, question=masked_q, answer=masked_answer, tools=looked, ms=ms,
                     tokens_in=tin, question_id=q.id, answer_id=a.id)
    chunks.append(_compact(masked_q, masked_answer, looked))   # later turns carry only what a follow-up needs
    conv.history, conv.standins, conv.last_at = chunks[-KEEP_CHUNKS:], st.table, utcnow()
    return {"ok": True, "status": "OK", "answer": answer, "sources": _dedupe(sources)[:15], "steps": steps, "choices": choices, "proposal": proposal,
            "fact": fact, "conversation_id": conv.id, "action_id": a.id, "model": model, "ms": ms}


CALL_TEXT = re.compile(r"<call:[^>]*>?.*$", re.S)                  # a tool call the model wrote as text
LOOKED_NOTE = re.compile(r"\n?\s*LOOKED UP:.*$", re.M)          # our history note, copied into an answer
ELEMENT_ID = re.compile(r"\s*\(?\*{0,2}`?\be\d{1,3}\b`?\*{0,2}\)?(?=[\s.,:;)]|$)")   # screen ids (e12) are for show_steps only


JSON_BLOCK = re.compile(r"```(?:json)?\s*([\[{].*?[\]}])\s*```|(\[\s*\{\s*\"text\".*?\}\s*\])", re.S)


def _steps_from_text(text: str) -> tuple[str, list]:
    """The model sometimes writes its show_steps call as JSON in the answer: take it out and use it as the steps."""
    found = []
    def take(m):
        raw = m.group(1) or m.group(2)
        try:
            data = json.loads(raw)
        except ValueError:
            return m.group(0)
        items = data.get("steps") if isinstance(data, dict) else data
        if isinstance(items, list) and all(isinstance(x, dict) and x.get("text") for x in items):
            found.extend(items)
            return ""
        return m.group(0)
    return JSON_BLOCK.sub(take, text or ""), found


def _choices_from_text(text: str) -> tuple[str, list]:
    """A ```json {"choices": [...]}``` block the model wrote into the answer: take it out, return it as buttons."""
    found = []

    def take(m):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            return m.group(0)
        items = data.get("choices") if isinstance(data, dict) else None
        if isinstance(items, list) and all(isinstance(x, dict) and (x.get("label") or x.get("ask")) for x in items):
            found.extend({"label": str(x.get("label") or x.get("ask"))[:60], "ask": str(x.get("ask") or x.get("label"))[:300]}
                         for x in items[:6])
            return ""
        return m.group(0)
    text = re.sub(r"```(?:json)?\s*(\{.*?\})\s*```", take, text or "", flags=re.S)

    def link(m):                                     # "- [LR Pending](ask: 'LR Pending dikhao')"
        found.append({"label": m.group(1).strip()[:60], "ask": m.group(2).strip()[:300]})
        return ""
    text = re.sub(r"^[ \t]*[-*\u2022]?[ \t]*\[([^\]\n]{1,60})\]\(ask:\s*['\"]?([^'\")\n]{1,300})['\"]?\)[ \t]*$", link, text, flags=re.M)
    return text.strip(), found[:6]


LEAD_JUNK = re.compile(r"^[\u0600-\u06FF\u0750-\u077F#~`|\s]+")   # stray characters some answers start with


def _as_typed(name_with_tokens: str, question: str, real=lambda t: None) -> str | None:
    """A new name the AI wrote with stand-ins in it ('Shree CUSTOMER_5 Roadlines' because 'Ganesh' is part of a
    customer's name) is taken back from the person's own words, so another record's full name never slips in.
    A stand-in is replaced by the typed words just before / after the plain words that are part of that record."""
    if not TOKEN_RE.search(name_with_tokens or "") or TOKEN_RE.fullmatch((name_with_tokens or "").strip()):
        return None                                  # no stand-in, or exactly one known name: use it as it is
    words = re.findall(r"\S+", question or "")
    low = [w.lower().strip(",.") for w in words]
    pieces = re.split(r"(\b(?:CUSTOMER|TRANSPORTER|PRINCIPAL|AUTO|PERSON|AMOUNT|PHONE|GSTIN)_\d+\b)", name_with_tokens)
    for start in range(len(words)):
        i, out, ok = start, [], True
        for piece in pieces:
            if not piece.strip():
                continue
            if TOKEN_RE.fullmatch(piece.strip()):
                inside = {x.lower() for x in re.findall(r"\w+", real(piece.strip()) or "")}
                took = 0
                while i < len(words) and took < 4 and (low[i] in inside or (DEVANAGARI.search(low[i]) and any(
                        same_word(latin(low[i]), x) for x in inside))):
                    out.append(words[i].strip(",."))
                    i, took = i + 1, took + 1
                ok = ok and took > 0
            else:
                for w in piece.split():
                    if i < len(words) and (low[i] == w.lower().strip(",.") or (
                            DEVANAGARI.search(low[i]) and same_word(latin(low[i]), w.strip(",.")))):
                        out.append(words[i].strip(",."))
                        i += 1
                    else:
                        ok = False
                        break
            if not ok:
                break
        if ok and out:
            return " ".join(out)
    return None


def _clean(text: str) -> str:
    """Drop what the model must not show the person: tool calls written as text and screen element ids."""
    text = ELEMENT_ID.sub("", CALL_TEXT.sub("", LOOKED_NOTE.sub("", text or ""))).strip()
    return LEAD_JUNK.sub("", text)


NAMED = re.compile(r'\*\*([^*\n]{2,60})\*\*()')                  # **Box** in the answer (quotes are often "or ...")
KEY_HINT = re.compile(r"\s*\bF\d{1,2}\b\s*$")                     # "Save LR numbers F6" -> "Save LR numbers"


def _auto_steps(answer: str, screen: dict) -> list[dict]:
    """The answer names a box or button that is on the screen but the AI did not light it up: light it up anyway
    (only exact labels from the screen report, at most 3, in the order the answer names them)."""
    labels = []
    for sect, key in (("grey_buttons", "text"), ("buttons", "text"), ("fields", "label")):
        for x in screen.get(sect) or []:
            if isinstance(x, dict) and x.get("id") and x.get(key):
                labels.append((KEY_HINT.sub("", str(x[key])).strip().lower(), str(x["id"]), str(x[key])))
    out, seen = [], set()
    for m in NAMED.finditer(answer or ""):
        name = KEY_HINT.sub("", (m.group(1) or m.group(2)).strip()).strip().lower()
        hit = next((l for l in labels if l[0] and l[0] == name), None)
        if hit and hit[1] not in seen:
            seen.add(hit[1])
            out.append({"text": hit[2], "target": hit[1], "target_text": hit[2]})
    return out[:3]


def _compact(masked_q: str, masked_answer: str, looked: list) -> list:
    """One earlier question for the history: the question, the answer and the look-ups (tool + filters) - never the
    tool rows themselves, which made later questions send 30,000+ tokens and take a minute."""
    note = "; ".join(f"{t['name']}({json.dumps(t['args'], ensure_ascii=False)[:200]})" for t in looked)
    text = (masked_answer or "(answered)")[:3000] + (f"\nLOOKED UP: {note}" if note else "")
    return [{"role": "user", "parts": [{"text": "QUESTION: " + masked_q}]}, {"role": "model", "parts": [{"text": text}]}]


def _trim(obj, rows: int = MAX_ROWS):
    """Long lists in a tool result are cut to `rows` for the AI (the count of the rest is kept)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(v, list) and len(v) > rows:
                out[k] = [_trim(x, rows) for x in v[:rows]]
                out[k + "_not_shown"] = len(v) - rows
            else:
                out[k] = _trim(v, rows)
        return out
    if isinstance(obj, list):
        return [_trim(x, rows) for x in obj]
    return obj


def _short(res) -> dict:
    """The tool output as plain JSON for the log (amounts and dates as text), cut when long."""
    s = json.dumps(res, ensure_ascii=False, default=str)
    return json.loads(s) if len(s) < 4000 else {"truncated": s[:4000]}


def _dedupe(sources: list) -> list:
    seen, out = set(), []
    for s in sources:
        k = s.get("url") or s.get("label")
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out
