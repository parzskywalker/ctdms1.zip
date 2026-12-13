"""v1.11.0 (Junior 2.0 step 1): case memory, signals, owner approval, shorter prompts, live steps, Hindi-script English."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.models import OsaiCase, OsaiFact, User
from app.osai import agent, memory
from app.osai.privacy import Standins
from app.osai.providers import FakeProvider
from app.services import settings_service as cfg


@pytest.fixture()
def junior(db):
    cfg.set_value(db, "osai.enabled", True)
    db.commit()
    yield
    agent._test_provider = None
    cfg.set_value(db, "osai.enabled", False)
    db.commit()


def _ask(w, q, **kw):
    return w.post("/osai/ask", {"question": q, "screen": "{}", **kw}).json()


def _case(db, answer_id):
    db.expire_all()
    return db.scalar(select(OsaiCase).where(OsaiCase.answer_id == answer_id))


def test_each_answer_becomes_a_case_with_neutral_stand_ins_and_signals_score_it(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"calls": [{"name": "find_invoices", "args": {}}]}, {"text": "3 invoices."}])
    w = web("cfa.raipur")
    r = _ask(w, "Raipur ke pending invoice kitne hai?")
    c = _case(db, r["action_id"])
    assert c is not None and c.status == "NEW" and c.tools[0]["name"] == "find_invoices" and c.version
    assert "3 invoices" in c.answer
    w.post("/osai/feedback", {"action_id": r["action_id"], "signal": "done"})
    assert _case(db, r["action_id"]).score == 2 and "done" in _case(db, r["action_id"]).signals
    w.post("/osai/feedback", {"action_id": r["action_id"], "helped": "1"})        # the old 👍 still works
    assert _case(db, r["action_id"]).score == 4
    assert w.post("/osai/feedback", {"action_id": r["action_id"], "signal": "corrected"}).status_code == 400  # needs text


def test_a_correction_waits_for_the_owner_and_is_used_only_after_approval(web, db, junior):
    """Bank 113 + 114: a correction is not used until approved; after approval it is the worked example; rejected never."""
    agent._test_provider = FakeProvider(script=[{"text": "LR Local raipur ka bhi chahiye."}])
    w = web("cfa.raipur")
    r = _ask(w, "Local raipur ka LR kya daalna hai?")
    w.post("/osai/feedback", {"action_id": r["action_id"], "signal": "corrected",
                              "text": "Galat hai - Local raipur ka LR nahi hota, box khaali chhodo"})
    c = _case(db, r["action_id"])
    assert "corrected" in c.signals and "khaali" in c.correction and c.status == "NEW"
    fake = FakeProvider(script=[{"text": "ok"}])
    agent._test_provider = fake
    _ask(w, "Local raipur ka LR kya daalna hai?", conversation_id="")
    assert "PAST CASES" not in fake.sent[0]                                     # before approval: not used
    admin = web("admin")
    assert "Junior wants to learn" in admin.get("/osai").text
    admin.post(f"/osai/cases/{c.id}/decide", {"decision": "approve", "correction": c.correction})
    fake = FakeProvider(script=[{"text": "ok"}])
    agent._test_provider = fake
    r2 = _ask(w, "Local raipur ke liye LR kya daalna hai?", conversation_id="")
    assert "PAST CASES" in fake.sent[0] and "khaali" in fake.sent[0]          # after approval: the right answer
    db.expire_all()
    a = db.get(__import__("app.models", fromlist=["OsaiAction"]).OsaiAction, r2["action_id"])
    assert "memory_used" in (a.flags or []) and a.data["memory"] == [c.id]
    admin.post(f"/osai/cases/{c.id}/decide", {"decision": "reject"})          # stop using it
    fake = FakeProvider(script=[{"text": "ok"}])
    agent._test_provider = fake
    _ask(w, "Local raipur ka LR kya daalna hai?", conversation_id="")
    assert "PAST CASES" not in fake.sent[0]


def test_only_the_owner_decides_what_junior_learns(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"text": "ok"}])
    w = web("cfa.raipur")
    r = _ask(w, "kuch bhi")
    c = _case(db, r["action_id"])
    w.post(f"/osai/cases/{c.id}/decide", {"decision": "approve"})
    assert _case(db, r["action_id"]).status == "NEW"


def test_asking_the_same_again_marks_the_last_answer_and_asks_for_a_different_try(web, db, junior):
    """Bank 116."""
    agent._test_provider = FakeProvider(script=[{"text": "Pata nahi."}])
    w = web("cfa.raipur")
    r = _ask(w, "kal ke din kitne exception aaye the?")
    fake = FakeProvider(script=[{"text": "12 exceptions."}])
    agent._test_provider = fake
    r2 = _ask(w, "kal ke din kitne exception aaye the??", conversation_id=r["conversation_id"])
    assert "reasked" in _case(db, r["action_id"]).signals
    assert "asked nearly the same thing" in fake.sent[0]


def test_follow_ups_carry_the_look_ups_but_never_the_old_rows(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"calls": [{"name": "refusals", "args": {"date_from": "2026-12-09"}}]},
                                                {"text": "Kal 2 refusals."}])
    w = web("cfa.raipur")
    r = _ask(w, "kal kitne scan refuse hue?")
    fake = FakeProvider(script=[{"text": "ok"}])
    agent._test_provider = fake
    _ask(w, "un sab ka reason batao", conversation_id=r["conversation_id"])
    sent = json.loads(fake.sent[0])
    history = json.dumps(sent["contents"][:-1], ensure_ascii=False)
    assert "LOOKED UP: refusals" in history and "2026-12-09" in history
    assert "functionResponse" not in history                                   # the rows are not sent again
    assert "FOLLOW-UPS" in sent["system"]


def test_the_handbook_goes_in_parts_and_the_matching_part_is_in():
    full = agent.handbook()
    part = memory.handbook_for("gate pass form me transporter kaise chunu", {"path": "/gatepass/new", "title": "New gatepass"})
    assert len(part) < len(full) * 0.8
    assert "The gate pass form" in part and "Mistakes and fixes" in part      # matching long part + short parts
    assert "not shown this time" in part


def test_hindi_script_english_is_read_as_english_and_never_hidden_as_a_name(web, db, junior):
    from app.models import Customer, Location
    loc = db.scalar(select(Location))
    for code, name in (("BNG1", "BENGAL"), ("BNG2", "BENGAL MEDICAL STORES")):
        if not db.scalar(select(Customer).where(Customer.code == code)):
            db.add(Customer(code=code, name=name, location_id=loc.id))
    db.commit()
    st = Standins().load_names(db)
    assert "इंग्लिश" in st.mask_text("शो मी द लिस्ट इन इंग्लिश")                  # "English" is never BENGAL
    masked = st.mask_text("बंगाल मेडिकल स्टोर्स का पेंडिंग इनवॉइस")
    assert "मेडिकल" not in masked and "CUSTOMER_" in masked                     # the real customer still is hidden
    assert "CUSTOMER_" in st.mask_text("बंगाल ka invoice")                       # one word that IS the name, exactly
    fake = FakeProvider(script=[{"text": "ok"}])
    agent._test_provider = fake
    _ask(web("cfa.raipur"), "बिफोर थिस वेयर थेरे एनी एक्सेप्सनस?")
    assert "READ AS: biphor this" in fake.sent[0] and "speaking ENGLISH" in fake.sent[0]


def test_a_fact_from_staff_waits_switched_off_for_the_owner(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"calls": [{"name": "remember_fact", "args": {"fact": "Ramu wale = Ramu Roadlines"}}]},
                                                {"text": "Theek hai."}])
    w = web("cfa.raipur")
    r = _ask(w, "ramu wale matlab Ramu Roadlines")
    w.post("/osai/fact", {"action_id": r["action_id"], "fact": r["fact"], "confirm": "1"})
    db.expire_all()
    f = db.scalar(select(OsaiFact).where(OsaiFact.fact == r["fact"]))
    assert f is not None and f.is_active is False


def test_the_answer_streams_its_steps_then_the_answer(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"calls": [{"name": "refusals", "args": {}}]}, {"text": "Koi refusal nahi."}])
    res = web("cfa.raipur").post("/osai/ask", {"question": "aaj scan refuse hue?", "screen": "{}", "stream": "1"})
    lines = [json.loads(x) for x in res.text.splitlines() if x.strip()]
    steps = [x["step"] for x in lines if "step" in x]
    assert steps[0] == "Soch raha hoon" and "Refused scans dekh raha hoon" in steps
    assert lines[-1]["done"] and lines[-1]["answer"] == "Koi refusal nahi."
    db.expire_all()
    a = db.get(__import__("app.models", fromlist=["OsaiAction"]).OsaiAction, lines[-1]["action_id"])
    assert len(a.data["rounds_ms"]) == 2


def test_long_tool_lists_reach_the_ai_cut_with_the_count_kept():
    out = agent._trim({"rows": list(range(50)), "nested": {"items": [{"x": i} for i in range(30)]}, "n": 50})
    assert len(out["rows"]) == agent.MAX_ROWS and out["rows_not_shown"] == 30
    assert len(out["nested"]["items"]) == agent.MAX_ROWS and out["nested"]["items_not_shown"] == 10 and out["n"] == 50


# ---------------------------------------------------------------- fixes from the live bank on the test site (13 Dec)
def test_our_history_note_never_shows_and_json_buttons_become_buttons(web, db, junior):
    agent._test_provider = FakeProvider(script=[{"text": "Koi nahi mila.\nLOOKED UP: exceptions({\"date_to\": \"2026-12-11\"})\n"
                                                 "```json\n{\"choices\": [{\"ask\": \"LR Pending list dikhao\", \"label\": \"LR Pending\"}]}\n```"}])
    r = _ask(web("cfa.raipur"), "koi exception?")
    assert "LOOKED UP" not in r["answer"] and "```" not in r["answer"] and "choices" not in r["answer"]
    assert r["choices"] == [{"label": "LR Pending", "ask": "LR Pending list dikhao"}]


def test_only_an_end_date_means_the_30_days_before_it(db):
    from datetime import date
    from app.osai.registry import REGISTRY, Context
    u = db.scalar(select(User).where(User.username == "admin"))
    ctx = Context(db=db, user=u, today=date(2026, 12, 13), screen={})
    for tool in ("exceptions", "refusals"):
        res = REGISTRY[tool].fn(ctx, date_to="2026-12-11")
        assert (res["date_from"], res["date_to"]) == ("2026-11-11", "2026-12-11"), tool


def test_everyday_words_and_near_sounds_are_not_names(db):
    from app.models import Customer, Location, Transporter
    loc = db.scalar(select(Location))
    for code, name in (("BINA1", "BINA ENTERPRISES"), ("ARH1", "ARIHANT PHARMA")):
        if not db.scalar(select(Customer).where(Customer.code == code)):
            db.add(Customer(code=code, name=name, location_id=loc.id))
    if not db.scalar(select(Transporter).where(Transporter.name == "ORIENT GOODS GARAGE")):
        db.add(Transporter(code="ORG1", name="ORIENT GOODS GARAGE"))
    db.commit()
    st = Standins().load_names(db)
    assert "bina gate scan" in st.mask_text("kal kaun se gate pass bina gate scan ke reh gaye")
    assert "CUSTOMER_" in st.mask_text("Bina Enterprises ka maal")                 # the full name still hides
    masked = st.mask_text("ओरिएंट वाले का रेट")
    assert "TRANSPORTER_" in masked and st.real(masked.split()[0]).upper().startswith("ORIENT")   # an Orient, never ARIHANT


def test_area_ranking_by_cartons(db):
    from datetime import date
    from app.osai.registry import REGISTRY, Context
    u = db.scalar(select(User).where(User.username == "admin"))
    res = REGISTRY["freight_summary"].fn(Context(db=db, user=u, today=date.today(), screen={}), group_by="area",
                                         sort_by="cases", date_from="2020-01-01")
    cases = [g["cases"] for g in res["groups"]]
    assert cases == sorted(cases, reverse=True)


def test_the_free_keys_minute_limit_gets_one_quiet_retry():
    import httpx
    from app.osai.providers import GeminiProvider
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "per minute"}})
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}],
                                         "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1}})
    p = GeminiProvider("k", "m", transport=httpx.MockTransport(handler))
    p.retry_wait = 0
    assert p.generate("s", [{"role": "user", "parts": [{"text": "hi"}]}], []).text == "ok" and len(calls) == 2


def test_urgent_trips_with_a_vehicle_number_as_the_reason_are_named_a_mistake(db):
    from datetime import date
    from app.models import DispatchException
    from app.osai.registry import REGISTRY, Context
    u = db.scalar(select(User).where(User.username == "admin"))
    db.add(DispatchException(kind="URGENT_TRIP", reason="CG04 MN 9750", user_id=u.id))
    db.add(DispatchException(kind="URGENT_TRIP", reason="hospital order, labels later", user_id=u.id))
    db.commit()
    res = REGISTRY["exceptions"].fn(Context(db=db, user=u, today=date.today(), screen={}), kind="dispatch_exception")
    marked = [c for c in res["items"] if "MISTAKE" in c["label"]]
    assert len(marked) == 1 and marked[0]["why"] == "CG04 MN 9750"


def test_hiding_names_is_fast_with_thousands_of_names():
    import time
    st = Standins()
    st.names = [(f"NAME{i} PARTY{i}", "CUSTOMER", f"NAME{i} PARTY{i}") for i in range(3000)]
    t = time.monotonic()
    for _ in range(200):
        st.mask_text("label not printed yet (at loading) for name17 party17")
    assert time.monotonic() - t < 1.0
    assert "CUSTOMER_" in st.mask_text("name17 party17 ka maal")


def test_markdown_ask_links_become_buttons():
    text, ch = agent._choices_from_text("Pata nahi.\n\n- [Ask about pending LRs](ask: 'LR Pending ki list dikhao')\n"
                                        "- [Check TBB](ask: 'TBB left to pay dikhao')")
    assert text == "Pata nahi." and ch == [{"label": "Ask about pending LRs", "ask": "LR Pending ki list dikhao"},
                                           {"label": "Check TBB", "ask": "TBB left to pay dikhao"}]
