"""v1.10 (AI agent) - OSAI foundation tables, shared by every OSAI agent (OSAI Helper first).

* osai_actions: the action log. Every question, answer, tool call, proposal, approval, feedback and error, with who,
  when, which model, what was sent to the AI (already masked), tokens, cost and time. APPEND-ONLY: database triggers
  refuse UPDATE and DELETE (created for create_all below and in migration 0026), so nobody - not even an admin with
  database access through the app - can change history. Pilot resets leave it alone.
* osai_conversations: one chat in the side panel; keeps the stand-in table (token -> real value) on OUR server only.
* osai_facts: shared memory - business facts an agent learnt, saved only after a person confirmed them.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DDL, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import utcnow


class OsaiConversation(Base):
    __tablename__ = "osai_conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    agent: Mapped[str] = mapped_column(String(40), default="osai_helper")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    standins: Mapped[dict | None] = mapped_column(JSON, default=dict)   # token -> real value (never sent anywhere)
    history: Mapped[list | None] = mapped_column(JSON, default=list)    # the masked turns, as sent to the AI

    user = relationship("User")


class OsaiAction(Base):
    __tablename__ = "osai_actions"
    __table_args__ = (Index("ix_osai_actions_ts", "ts"), Index("ix_osai_actions_conv", "conversation_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    username: Mapped[str | None] = mapped_column(String(50))
    cfa_ids: Mapped[list | None] = mapped_column(JSON)          # the asker's depots (managers see their depots' log)
    agent: Mapped[str] = mapped_column(String(40), default="osai_helper")
    kind: Mapped[str] = mapped_column(String(20), index=True)   # QUESTION ANSWER TOOL_CALL PROPOSAL APPROVAL FACT FEEDBACK ERROR
    tool: Mapped[str | None] = mapped_column(String(60))
    trust: Mapped[str | None] = mapped_column(String(10))       # suggest / approve / auto
    screen: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str | None] = mapped_column(Text)              # what the person saw / typed (real values)
    data: Mapped[dict | None] = mapped_column(JSON)             # tool input / output, sources, steps
    sent: Mapped[str | None] = mapped_column(Text)              # exactly what went to the AI (masked)
    model: Mapped[str | None] = mapped_column(String(80))
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="OK")  # OK ERROR REFUSED BUSY OFF
    flags: Mapped[list | None] = mapped_column(JSON)            # e.g. ["angry"], ["unsolved"], ["helped"]
    ref_id: Mapped[int | None] = mapped_column(Integer)          # the action this one answers / rates


class OsaiFact(Base):
    __tablename__ = "osai_facts"

    id: Mapped[int] = mapped_column(primary_key=True)
    fact: Mapped[str] = mapped_column(Text)
    agent: Mapped[str] = mapped_column(String(40), default="osai_helper")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    created_by = relationship("User")


class OsaiProposal(Base):
    """v1.10.2: something an agent PREPARED for a person to check - a new transporter with its rate card, or a rate
    change. Nothing reaches the masters until a person with ai.approve approves it on the Approvals screen; then
    CTDMS creates it through the same services as the rate-card screen. DRAFT (the agent made it) -> SUBMITTED (the
    person checked it and sent it) -> APPROVED / REJECTED, or CANCELLED."""
    __tablename__ = "osai_proposals"

    DRAFT, SUBMITTED, APPROVED, REJECTED, CANCELLED = "DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "CANCELLED"
    NEW_TRANSPORTER, RATE, INVOICE_FIX = "NEW_TRANSPORTER", "RATE", "INVOICE_FIX"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    cfa_id: Mapped[int | None] = mapped_column(ForeignKey("cfas.id"), index=True)   # his depot; None = every depot
    agent: Mapped[str] = mapped_column(String(40), default="osai_helper")
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="DRAFT", index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)          # what was prepared (+ the mobile he typed)
    warnings: Mapped[list | None] = mapped_column(JSON, default=list)
    action_id: Mapped[int | None] = mapped_column(Integer)           # the TOOL_CALL in the action log
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON)                # what was created (transporter id, rate ids)

    created_by = relationship("User", foreign_keys=[created_by_id])
    decided_by = relationship("User", foreign_keys=[decided_by_id])
    cfa = relationship("CFA")


# --------------------------------------------------------------------------- the action log cannot be changed
APPEND_ONLY_SQLITE = [
    "CREATE TRIGGER IF NOT EXISTS osai_actions_no_update BEFORE UPDATE ON osai_actions "
    "BEGIN SELECT RAISE(ABORT, 'osai_actions is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS osai_actions_no_delete BEFORE DELETE ON osai_actions "
    "BEGIN SELECT RAISE(ABORT, 'osai_actions is append-only'); END",
]
APPEND_ONLY_PG = [
    "CREATE OR REPLACE FUNCTION osai_actions_append_only() RETURNS trigger AS $$ "
    "BEGIN RAISE EXCEPTION 'osai_actions is append-only'; END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS osai_actions_no_change ON osai_actions",
    "CREATE TRIGGER osai_actions_no_change BEFORE UPDATE OR DELETE ON osai_actions "
    "FOR EACH ROW EXECUTE FUNCTION osai_actions_append_only()",
]

for _sql in APPEND_ONLY_SQLITE:
    event.listen(OsaiAction.__table__, "after_create", DDL(_sql).execute_if(dialect="sqlite"))
for _sql in APPEND_ONLY_PG:
    event.listen(OsaiAction.__table__, "after_create", DDL(_sql).execute_if(dialect="postgresql"))


class OsaiCase(Base):
    """v1.11 (Junior 2.0, phase 0.1): one answered question and how it ended - the warehouse brain's memory. Question,
    answer and correction hold NEUTRAL stand-ins (<CUSTOMER>, <AMOUNT>), never real names. The score comes from the
    signals (app/osai/memory.py). Only APPROVED cases are ever shown to the AI; the owner decides on the Junior admin page."""
    __tablename__ = "osai_cases"

    NEW, APPROVED, REJECTED = "NEW", "APPROVED", "REJECTED"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    agent: Mapped[str] = mapped_column(String(40), default="osai_helper")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    cfa_id: Mapped[int | None] = mapped_column(ForeignKey("cfas.id"))      # the asker's one depot; None = all CTDMS
    screen: Mapped[str | None] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    correction: Mapped[str | None] = mapped_column(Text)                    # "Galat hai - sahi ye hai" (masked)
    tools: Mapped[list | None] = mapped_column(JSON, default=list)          # [{"name", "args"}] the look-ups used
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    signals: Mapped[list | None] = mapped_column(JSON, default=list)        # helped / done / unsolved / reasked / ...
    score: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="NEW", index=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    version: Mapped[str | None] = mapped_column(String(20))                 # the CTDMS version it was learnt on
    question_id: Mapped[int | None] = mapped_column(Integer)
    answer_id: Mapped[int | None] = mapped_column(Integer, index=True)

    user = relationship("User", foreign_keys=[user_id])
