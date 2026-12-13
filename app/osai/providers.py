"""The AI behind an OSAI agent - swappable. One small interface:

    generate(system, contents, tools) -> Reply(text, calls, content, tokens_in, tokens_out, model)

`contents` is the conversation in the provider's own format (kept as it came back, so details such as Gemini's thought
signatures survive unchanged); `tools` are registry.Tool objects. Two providers today:
* GeminiProvider - Google AI Studio key (CTDMS_GEMINI_API_KEY), plain HTTPS, no extra package
* FakeProvider   - the scripted practice AI: offline, free, always the same; used by the tests and for demos
Adding another (Claude, DeepSeek, an open model) = one more class here + its names in models.py.
"""
from __future__ import annotations

import json
import time
import re
from dataclasses import dataclass, field

import httpx


class ProviderError(Exception):
    """The AI could not answer (network, key, refused). .kind: NETWORK / KEY / BUSY / BAD."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


@dataclass
class Reply:
    text: str = ""
    calls: list = field(default_factory=list)     # [{"name", "args", "id"}]
    content: dict | None = None                    # the model turn to append to the conversation
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""


def tool_result_turn(results: list[tuple[dict, dict]]) -> dict:
    """[(call, result)] -> the user turn that carries the tool results back (Gemini format, also used by the fake)."""
    return {"role": "user", "parts": [{"functionResponse": {k: v for k, v in (
        ("name", c["name"]), ("id", c.get("id")), ("response", {"result": r})) if v is not None}} for c, r in results]}


def _google_reason(r) -> str:
    """Google's own error message (for the action log; never contains the key)."""
    try:
        return str((r.json().get("error") or {}).get("message") or "")[:300]
    except ValueError:
        return (r.text or "")[:200]


class GeminiProvider:
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, key: str, model: str, timeout: float = 45.0, transport=None):
        self.key, self.model, self.timeout, self.transport = key, model, timeout, transport
        self.retry_wait = 6.0

    def generate(self, system: str, contents: list[dict], tools: list) -> Reply:
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents}
        if tools:
            body["tools"] = [{"functionDeclarations": [
                {"name": t.name, "description": t.description, "parametersJsonSchema": t.params} for t in tools]}]
        r = None
        for attempt in range(2):            # Google's short outages (5xx) and the per-minute limit (429): one quiet retry
            try:
                with httpx.Client(timeout=self.timeout, transport=self.transport) as c:
                    r = c.post(self.URL.format(model=self.model), json=body,
                               headers={"x-goog-api-key": self.key, "Content-Type": "application/json"})
            except httpx.TimeoutException as e:
                raise ProviderError("NETWORK", "The AI took too long to answer") from e
            except httpx.HTTPError as e:
                raise ProviderError("NETWORK", "No connection to the AI") from e
            if r.status_code not in (429, 500, 502, 503, 504) or attempt:
                break
            time.sleep(self.retry_wait if r.status_code == 429 else 2)   # 429: the free key's per-minute limit
        why = _google_reason(r)
        if r.status_code == 429:
            raise ProviderError("BUSY", f"The free AI limit is reached for now ({why})")
        if r.status_code in (500, 502, 503, 504):
            raise ProviderError("BUSY", f"Google's AI is busy / unavailable ({r.status_code}: {why})")
        if r.status_code in (401, 403) or (r.status_code == 400 and "API key" in r.text):
            raise ProviderError("KEY", f"The AI key is missing or not accepted ({why})")
        if r.status_code >= 400:
            raise ProviderError("BAD", f"The AI refused the request ({r.status_code}: {why})")
        data = r.json()
        cand = (data.get("candidates") or [{}])[0]
        content = cand.get("content") or {"role": "model", "parts": []}
        content.setdefault("role", "model")
        parts = content.get("parts") or []
        usage = data.get("usageMetadata") or {}
        return Reply(
            text="".join(p.get("text", "") for p in parts if not p.get("thought")).strip(),
            calls=[{"name": p["functionCall"]["name"], "args": p["functionCall"].get("args") or {},
                    "id": p["functionCall"].get("id")} for p in parts if p.get("functionCall")],
            content=content, tokens_in=int(usage.get("promptTokenCount") or 0),
            tokens_out=int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0),
            model=data.get("modelVersion") or self.model)

    def list_models(self) -> list[str]:
        try:
            with httpx.Client(timeout=20, transport=self.transport) as c:
                r = c.get("https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": self.key})
        except httpx.HTTPError as e:
            raise ProviderError("NETWORK", "No connection to the AI") from e
        if r.status_code >= 400:
            raise ProviderError("KEY" if r.status_code in (400, 401, 403) else "BAD", f"Model list refused ({r.status_code})")
        return sorted(m["name"].split("/", 1)[-1] for m in r.json().get("models", [])
                      if "generateContent" in (m.get("supportedGenerationMethods") or []))


# --------------------------------------------------------------------------- the practice AI
GREY_WORDS = re.compile(r"button|batan|बटन|grey|gray|kaam|work|chal|ho\s*n?a?hi|nahi|nhi|generate|kyu|kyon|क्यों|"
                        r"नहीं|stuck|atak|problem", re.I)


class FakeProvider:
    """Offline practice AI. With a script (list of Reply-like dicts) it plays it back in order - used by tests to drive
    exact tool calls. Without one it follows a few simple rules on the latest question and screen report, so a demo
    works with no key: a grey button is explained and lit up, money questions use freight_summary, others find_invoices.
    It also behaves like a careful AI: it uses the stand-in tokens it was given, never real names."""

    def __init__(self, script: list | None = None):
        self.script = list(script or [])
        self.model = "practice"
        self.calls_seen: list = []
        self.sent: list = []

    def generate(self, system: str, contents: list[dict], tools: list) -> Reply:
        self.sent.append(json.dumps({"system": system, "contents": contents}, ensure_ascii=False, default=str))
        tin = len(self.sent[-1]) // 4
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            return Reply(text=step.get("text", ""), calls=step.get("calls", []), tokens_in=tin, tokens_out=40,
                         content={"role": "model", "parts": [{"text": step.get("text", "")}] + [
                             {"functionCall": {"name": c["name"], "args": c.get("args", {})}} for c in step.get("calls", [])]},
                         model=self.model)
        last = contents[-1] if contents else {}
        results = [p["functionResponse"] for p in last.get("parts", []) if "functionResponse" in p]
        if results:                                        # second round: write the answer from what the tools said
            text = self._answer(results)
            return Reply(text=text, content={"role": "model", "parts": [{"text": text}]}, tokens_in=tin, tokens_out=60,
                         model=self.model)
        question, screen = self._question(last)
        call = self._choose(question, screen, {t.name for t in tools})
        content = {"role": "model", "parts": [{"functionCall": call}]} if call else None
        if call:
            return Reply(calls=[{**call, "id": None}], content=content, tokens_in=tin, tokens_out=30, model=self.model)
        text = ("Main CTDMS mein madad karta hoon. Kya atka hai - kaunsa screen ya kaunsa button?"
                if question.strip() else "Bataiye, kya madad chahiye?")
        return Reply(text=text, content={"role": "model", "parts": [{"text": text}]}, tokens_in=tin, tokens_out=20,
                     model=self.model)

    @staticmethod
    def _question(turn: dict) -> tuple[str, dict]:
        text = "".join(p.get("text", "") for p in turn.get("parts", []))
        q = text.split("QUESTION:", 1)[-1].split("SCREEN:", 1)[0].strip()
        screen = {}
        if "SCREEN:" in text:
            try:
                screen = json.loads(text.split("SCREEN:", 1)[1].strip())
            except ValueError:
                screen = {}
        return q, screen

    @staticmethod
    def _choose(q: str, screen: dict, allowed: set) -> dict | None:
        grey = [b for b in (screen.get("grey_buttons") or []) if b.get("why")]
        if grey and GREY_WORDS.search(q) and "show_steps" in allowed:
            b = grey[0]
            why = re.sub(r"^\s*To generate:\s*", "", b["why"]).rstrip(".")
            steps = [{"text": part.strip().capitalize(),
                      "target_text": re.sub(r"^(choose|enter|give|tick|add|type)\s+(the\s+|a\s+)?", "", part.strip(), flags=re.I)}
                     for part in why.split(";") if part.strip()]
            steps.append({"text": f"Then press {b.get('text') or 'the button'}", "target": b.get("id")})
            return {"name": "show_steps", "args": {"steps": steps, "why": why}}
        tokens = re.findall(r"\b(PRINCIPAL|TRANSPORTER|CUSTOMER)_\d+\b", q)
        if re.search(r"kitna|kharch|bhada|bhaada|freight|cost|paisa|भाड़ा|खर्च", q, re.I) and "freight_summary" in allowed:
            args = {"group_by": "principal"}
            for t in re.findall(r"\b(?:PRINCIPAL|TRANSPORTER|CUSTOMER)_\d+\b", q):
                args[t.split("_")[0].lower()] = t
            return {"name": "freight_summary", "args": args}
        if tokens or re.search(r"invoice|maal|gaya|gaye|bill", q, re.I):
            args = {}
            for t in re.findall(r"\b(?:PRINCIPAL|TRANSPORTER|CUSTOMER)_\d+\b", q):
                args[t.split("_")[0].lower()] = t
            return {"name": "find_invoices", "args": args} if "find_invoices" in allowed else None
        return None

    @staticmethod
    def _answer(results: list[dict]) -> str:
        r = results[0]
        res = (r.get("response") or {}).get("result") or {}
        if r.get("name") == "show_steps":
            return f"Button grey hai kyunki: {res.get('why') or 'kuch bharna baaki hai'}. Neeche peele (yellow) steps follow karo."
        if res.get("found") == 0:
            return "Kuch nahi mila."
        bits = [f"{k}: {v}" for k, v in (res.get("summary") or res.get("total") or {}).items()] if isinstance(
            res.get("summary") or res.get("total"), dict) else []
        return "Yeh mila - " + (", ".join(bits) if bits else json.dumps(res, ensure_ascii=False)[:300])
