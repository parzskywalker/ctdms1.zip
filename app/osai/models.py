"""AI model names and prices - the ONE place to change them (System Settings > osai.model picks the active one).

Names are what the Gemini key offered on 9 Dec 2026 (Administration > CTDMS Junior (AI) > "List models the key offers" shows
the current list). Prices are US$ per million tokens and only used to show what a question WOULD cost on a paid key; on
the free key the bill is 0. None = not filled in (only tokens are shown).
"""
from __future__ import annotations

MODELS: dict[str, dict] = {
    # Fast and light - answered in about 1 second on 9 Dec while the bigger Flash models were timing out.
    "gemini-flash-lite-latest": {"provider": "gemini", "label": "Gemini Flash-Lite (latest)", "usd_in": None, "usd_out": None},
    "gemini-3.5-flash-lite": {"provider": "gemini", "label": "Gemini 3.5 Flash-Lite", "usd_in": None, "usd_out": None},
    "gemini-3.1-flash-lite": {"provider": "gemini", "label": "Gemini 3.1 Flash-Lite", "usd_in": None, "usd_out": None},
    # Bigger, smarter, slower (and busier on the free key).
    "gemini-flash-latest": {"provider": "gemini", "label": "Gemini Flash (latest)", "usd_in": None, "usd_out": None},
    "gemini-3.5-flash": {"provider": "gemini", "label": "Gemini 3.5 Flash", "usd_in": None, "usd_out": None},
    "gemini-3.8-flash": {"provider": "gemini", "label": "Gemini 3.8 Flash", "usd_in": None, "usd_out": None},
    # The scripted practice AI: no internet, always the same answers. Used by the tests and for demos without a key.
    "practice": {"provider": "fake", "label": "Practice AI (scripted, offline)", "usd_in": 0, "usd_out": 0},
}

DEFAULT_MODEL = "gemini-flash-lite-latest"


def info(name: str | None) -> dict:
    name = name or DEFAULT_MODEL
    return {"name": name, **MODELS.get(name, {"provider": "gemini", "label": name, "usd_in": None, "usd_out": None})}


def cost_usd(name: str | None, tokens_in: int, tokens_out: int):
    m = info(name)
    if m.get("usd_in") is None or m.get("usd_out") is None:
        return None
    return round((tokens_in * m["usd_in"] + tokens_out * m["usd_out"]) / 1_000_000, 6)
