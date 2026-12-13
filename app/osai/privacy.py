"""Stand-ins: what leaves CTDMS for the AI never carries a customer / transporter / principal / auto / person name,
an amount, a phone number or a GSTIN. Each is replaced by a token (CUSTOMER_3, AMOUNT_7...) and the table token -> real
value stays on our server (in the conversation row). The answer is shown with the real values put back.

Three ways out are covered:
* the person's question and the screen report - names matched against the masters (full name, the name without words
  like TRANSPORT / MEDICAL, and a unique first word: "gudda" finds GUDDA TRANSPORT); amounts, phones and GSTIN by pattern
* tool results - an ALLOW-LIST per field name: public fields pass, sensitive fields become tokens, any other field is
  dropped (free text such as remarks and reasons never leaves, which also shuts the door on instructions hidden in data)
* tokens the AI writes back - turned into real values; an unknown token is never shown as if it were real.
"""
from __future__ import annotations

import re
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import select

TOKEN_RE = re.compile(r"\b(CUSTOMER|TRANSPORTER|PRINCIPAL|AUTO|PERSON|AMOUNT|PHONE|GSTIN)_(\d+)\b")
AMOUNT_RE = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?-?\d[\d,]*(?:\.\d+)?", re.I)
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9](?:[ -]?\d){9}(?!\d)")   # also typed in pieces: 98261 23456
GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")

# words that do not identify a party on their own ("GUDDA TRANSPORT" is found by "gudda")
# v1.11: everyday Hindi / English words never hide as a name on their own ("bina gate scan" is not BINA ENTERPRISES).
EVERYDAY = {"BINA", "SAB", "SABHI", "KAL", "AAJ", "MAAL", "MAL", "GAADI", "GADI", "NAYA", "NAYE", "PURANA", "BADA",
            "CHHOTA", "ACHHA", "SAHI", "GALAT", "KAAM", "PAISA", "BILL", "RATE", "CASE", "CASES", "LABEL", "SCAN",
            "LOAD", "PASS", "TODAY", "ALL", "BEST", "GOOD", "FAST", "QUICK", "STAR", "KING", "PRIME", "TOP", "ONE",
            "FIRST", "LIFE", "CARE", "HEALTH", "WELL", "JALDI", "ABHI", "PEHLE", "BAAD", "WAPAS", "TEZ", "SAATH"}
GENERIC = {"TRANSPORT", "TRANSPORTS", "CARRIER", "CARRIERS", "ROADLINES", "ROADWAYS", "LOGISTICS", "GARAGE", "GAREG",
           "GOODS", "CARGO", "MOVERS", "PACKERS", "EXPRESS", "SERVICE", "SERVICES", "MEDICAL", "MEDICALS", "MEDICOSE",
           "MEDICOS", "MEDICINE", "MEDICINES", "AGENCY", "AGENCIES", "STORE", "STORES", "PHARMA", "PHARMACY",
           "PHARMACEUTICALS", "DISTRIBUTORS", "DISTRIBUTOR", "ENTERPRISES", "TRADERS", "SURGICAL", "SURGICALS",
           "HOSPITAL", "CLINIC", "LTD", "LIMITED", "PVT", "PRIVATE", "AND", "CO", "COMPANY", "THE", "NEW", "SHREE",
           "SHRI", "SRI", "M/S", "MS", "AUTO", "TEMPO", "RIKSHAW", "RICKSHAW", "LOCAL", "INDIA", "STOCKIST",
           "SYSTEM", "ADMIN", "ADMINISTRATOR", "USER", "DEMO", "TEST", "OPERATOR", "MANAGER", "DEPOT", "GATE",
           "STAFF", "ACCOUNTS", "GUARD", "CHECKER", "VIEWER", "MANAGEMENT", "DISPATCH", "TRAINING", "PRACTICE"}

# tool result fields: public (sent as they are) and sensitive (sent as tokens). Anything else is dropped.
PUBLIC = {
    "id", "n", "rank", "invoice_no", "invoice_date", "date", "dispatch_date", "time", "when", "day", "month",
    "area", "location", "depot", "depot_code", "city", "cases", "boxes", "cartons", "invoices", "count", "trips",
    "status", "state", "gatepass", "dispatch_no", "loading", "loadings", "vehicle", "lr_no", "mode", "pickup",
    "effective_from", "effective_to", "from", "to", "action", "what", "result", "scanned", "total", "loaded",
    "complete", "short", "gone_out", "void", "label", "note", "notes_public", "found", "more", "group_by", "basis",
    "above_usual_pct", "level", "scope", "missing", "pending", "next", "question", "kind", "club", "screen",
    "date_from", "date_to", "rate_status", "is_current", "payment", "receiving", "items", "rows", "groups",
    "history", "refusals", "invoice_list", "summary", "previous", "current", "later", "per_case_basis", "code",
    "where", "started", "shown", "pending", "why", "error", "loadings",
    # whats_on_now (1.10.1) and get_gatepass's note
    "now", "part_of_day", "work", "invoices_without_labels", "labels_not_confirmed", "open_loads",
    "gatepasses_not_gone_out", "oldest", "gone_out_without_lr", "exceptions", "rate_missing", "deliveries_pending",
    "dispatched_today", "approvals_waiting_for_you", "suggested_next", "job", "url", "load", "since", "made",
    "money_note", "prepared", "problems", "warnings", "proposal_id", "choices_for_person", "invoices",
    "duplicates_found",
}
SENSITIVE = {
    "customer": "CUSTOMER", "party": "CUSTOMER", "transporter": "TRANSPORTER", "garage": "TRANSPORTER",
    "principal": "PRINCIPAL", "company": "PRINCIPAL", "auto": "AUTO", "local_auto": "AUTO", "user": "PERSON",
    "by": "PERSON", "person": "PERSON", "freight": "AMOUNT", "amount": "AMOUNT", "rate": "AMOUNT",
    "rate_per_case": "AMOUNT", "per_case": "AMOUNT", "sales": "AMOUNT", "value": "AMOUNT", "paid": "AMOUNT",
    "tbb": "AMOUNT", "balance": "AMOUNT", "charge": "AMOUNT", "auto_charge": "AMOUNT", "usual_per_case": "AMOUNT",
    "phone": "PHONE", "mobile": "PHONE", "gstin": "GSTIN", "started_by": "PERSON",
    "customers": "CUSTOMER",
}


def _key(s: str) -> str:
    return re.sub(r"[^A-Z0-9 ]+", " ", (s or "").upper()).strip()


class Standins:
    def __init__(self, table: dict | None = None):
        self.table: dict[str, str] = dict(table or {})                 # token -> real
        self._rev = {(v, k.split("_")[0]): k for k, v in self.table.items()}
        self.names: list[tuple[str, str, str]] = []                    # (pattern key, kind, real name)

    # ---------------------------------------------------------------- tokens
    def token(self, kind: str, real) -> str:
        real = str(real)
        hit = self._rev.get((real, kind))
        if hit:
            return hit
        n = 1 + sum(1 for k in self.table if k.startswith(kind + "_"))
        tok = f"{kind}_{n}"
        self.table[tok], self._rev[(real, kind)] = real, tok
        return tok

    def real(self, token: str) -> str | None:
        return self.table.get(token)

    # ---------------------------------------------------------------- names known to CTDMS
    def load_names(self, db, user=None, only_visible: bool = False) -> "Standins":
        """All party names (masking on the server: even a name from another depot typed into a question is hidden).
        only_visible=True: only the customers this person may see - for lists sent to their browser."""
        from app.models import Company, Customer, OutsideAuto, Transporter, User
        if only_visible and user is not None:
            from app.services.scope import visible_customers
            rows = [("CUSTOMER", c.name) for c in visible_customers(db, user)]
        else:
            rows = [("CUSTOMER", n) for (n,) in db.execute(select(Customer.name))]
        rows += [("TRANSPORTER", n) for (n,) in db.execute(select(Transporter.name))]
        rows += [("PRINCIPAL", n) for (n,) in db.execute(select(Company.name))]
        rows += [("PRINCIPAL", c) for (c,) in db.execute(select(Company.code))]
        rows += [("AUTO", n) for (n,) in db.execute(select(OutsideAuto.name))]
        rows += [("PERSON", n) for (n,) in db.execute(select(User.full_name)) if n]
        from app.models import CFA, Location
        places = {_key(n) for (n,) in db.execute(select(Location.name))}          # areas and depots are not names:
        places |= {_key(n) for (n,) in db.execute(select(CFA.name))}              # "RAIPUR SURGICALS" must not turn
        places |= {_key(n) for (n,) in db.execute(select(CFA.city)) if n}          # the area "Raipur" into a stand-in
        firsts: dict[str, set] = {}
        for kind, name in rows:
            k = _key(name)
            if not k:
                continue
            words = k.split()
            core = " ".join(w for w in words if w not in GENERIC)
            if not core:
                continue          # only generic words ("Administrator", "Local Auto"): not a name to hide
            for pat in {k, core}:
                if len(pat) >= 3 and (pat == k or pat not in places) and not (" " not in pat and pat in EVERYDAY):
                    self.names.append((pat, kind, name))
            if words and len(words[0]) >= 4 and words[0] not in GENERIC | EVERYDAY and words[0] not in places:
                firsts.setdefault(words[0], set()).add((kind, name))
        for w, owners in firsts.items():
            if len(owners) == 1:                       # a first word that belongs to one party only
                kind, name = next(iter(owners))
                self.names.append((w, kind, name))
        self.names.sort(key=lambda x: -len(x[0]))      # longest match first
        return self

    def _deva_hits(self, text: str) -> list[tuple[int, int, str, str]]:
        """Names written in Hindi script ("तुलसियान एजेंसीज") that sound like a known name: (start, end, kind, name)."""
        from app.osai.translit import latin, same_name, skeleton
        hits = []
        for run in re.finditer(r"[\u0900-\u097F]+(?:\s+[\u0900-\u097F]+)*", text or ""):
            words = [(m.start() + run.start(), m.end() + run.start(), m.group(0))
                     for m in re.finditer(r"[\u0900-\u097F]+", run.group(0))]
            i = 0
            while i < len(words):
                found = None
                for size in (4, 3, 2, 1):
                    chunk = words[i:i + size]
                    if len(chunk) < size:
                        continue
                    typed = " ".join(w for _a, _b, w in chunk)
                    if size == 1 and len(skeleton(latin(typed))) < 3:
                        continue                     # "में", "डेट": too short to be anybody's name
                    for pat, kind, name in self.names:
                        if size == 1 and (len(pat) < 5 or " " in pat or skeleton(latin(typed)) != skeleton(pat)
                                          or SequenceMatcher(None, latin(typed).lower(), pat.lower()).ratio() < 0.75):
                            continue                 # one word: same sounds AND close spelling ("ओरिएंट" is not ARIHANT)
                        if len(pat.split()) == size and same_name(typed, pat):
                            found = (chunk[0][0], chunk[-1][1], kind, name)
                            break
                    if found:
                        break
                if found:
                    hits.append(found)
                    i += size
                else:
                    i += 1
        return hits

    def _index(self) -> dict:
        """Names by their first word (longest first). v1.11: one regex per name per text took 0.16 s a text with
        live's ~2,500 names - 8-16 s per answer; a word look-up is instant."""
        if getattr(self, "_idx_n", -1) != len(self.names):
            idx: dict[str, list] = {}
            for pat, kind, name in self.names:
                toks = pat.split()
                if toks:
                    idx.setdefault(toks[0], []).append((toks, kind, name))
            for v in idx.values():
                v.sort(key=lambda x: -len(x[0]))
            self._idx, self._idx_n = idx, len(self.names)
        return self._idx

    def mask_text(self, text: str) -> str:
        if not text:
            return text or ""
        for a, b, kind, name in sorted(self._deva_hits(text), reverse=True):     # Hindi-script names first
            text = text[:a] + self.token(kind, name) + text[b:]
        out = GSTIN_RE.sub(lambda m: self.token("GSTIN", m.group(0)), text)
        out = AMOUNT_RE.sub(lambda m: self.token("AMOUNT", m.group(0)), out)
        out = PHONE_RE.sub(lambda m: self.token("PHONE", m.group(0)), out)
        up = out.upper()
        words = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[A-Z0-9]+", up)]
        idx, spans, i = self._index(), [], 0
        while i < len(words):                   # left to right; at each word the longest name that starts there
            for toks, kind, name in idx.get(words[i][2], ()):
                n = len(toks)
                if i + n <= len(words) and all(words[i + j][2] == toks[j] for j in range(1, n)):
                    spans.append((words[i][0], words[i + n - 1][1], self.token(kind, name)))
                    i += n
                    break
            else:
                i += 1
        for a, b, tok in sorted(spans, reverse=True):
            out = out[:a] + tok + out[b:]
        return out

    def mask_value(self, key: str, value):
        """One tool-result field: public as is, sensitive as a token, anything else dropped (returns ...)."""
        k = key.lower()
        if isinstance(value, dict):
            return self.mask_obj(value)
        if isinstance(value, list):
            out = [self.mask_value(key, v) if not isinstance(v, dict) else self.mask_obj(v) for v in value]
            return [v for v in out if v is not ...] if any(v is not ... for v in out) else ...
        if k in SENSITIVE:
            if value in (None, ""):
                return value
            if SENSITIVE[k] == "AMOUNT" and isinstance(value, (int, float, Decimal)):
                value = f"₹{Decimal(str(value)):,.2f}"
            return self.token(SENSITIVE[k], value)
        if k in PUBLIC:
            if isinstance(value, str):
                return self.mask_text(value)       # a public text field still may not carry a name or amount
            return value if not isinstance(value, Decimal) else str(value)
        return ...

    def mask_obj(self, obj: dict) -> dict:
        out = {}
        for k, v in obj.items():
            if k.startswith("_"):
                continue                          # _sources, _steps... are for our screen only
            m = self.mask_value(k, v)
            if m is not ...:
                out[k] = m
        return out

    def mask_screen(self, screen: dict | None) -> dict:
        """The screen report: every text in it goes through mask_text (field values, table cells, messages)."""
        def walk(x):
            if isinstance(x, str):
                return self.mask_text(x)[:400]
            if isinstance(x, list):
                return [walk(v) for v in x[:60]]
            if isinstance(x, dict):
                return {k: walk(v) for k, v in list(x.items())[:40]}
            return x
        return walk(screen or {})

    def leaks(self, text: str) -> list[str]:
        """Real names / amounts / phones still present in text meant for the AI (used by tests and the picture check)."""
        up = (text or "").upper()
        found = [name for pat, _k, name in self.names if len(pat) >= 5 and re.search(
            r"(?<![A-Z0-9])" + re.escape(pat) + r"(?![A-Z0-9])", up)]
        found += AMOUNT_RE.findall(text or "") + PHONE_RE.findall(text or "") + GSTIN_RE.findall(text or "")
        found += [name for _a, _b, _k, name in self._deva_hits(text or "")]      # a known name left in Hindi script
        return found

    # ---------------------------------------------------------------- back to real values
    def unmask(self, text: str) -> tuple[str, list[str]]:
        unknown = []

        def rep(m):
            tok = m.group(0)
            if tok in self.table:
                return self.table[tok]
            unknown.append(tok)
            return "(?)"
        return TOKEN_RE.sub(rep, text or ""), unknown

    def unmask_obj(self, obj):
        if isinstance(obj, str):
            return self.unmask(obj)[0]
        if isinstance(obj, list):
            return [self.unmask_obj(v) for v in obj]
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v) for k, v in obj.items()}
        return obj
