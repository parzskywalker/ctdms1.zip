"""The next code for a new master record (GUM0457 -> GUM0458; zeros kept), used by Master Settings and by the
OSAI Helper when an approved proposal creates a transporter."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def next_code(db: Session, model) -> tuple[str | None, str | None]:
    """The code of the last record entered, and the next one after it, skipping codes already used. None when the
    last code does not end in a number."""
    last = db.scalar(select(model.code).where(model.code.isnot(None)).order_by(model.id.desc()).limit(1))
    m = re.fullmatch(r"(.*?)(\d+)", (last or "").strip())
    if not m:
        return last, None
    head, num = m.group(1), m.group(2)
    for i in range(1, 200):
        cand = f"{head}{int(num) + i:0{len(num)}d}"
        if not db.scalar(select(model.id).where(func.upper(model.code) == cand.upper())):
            return last, cand
    return last, None
