"""v1.10 (AI agent) - OSAI foundation: action log (append-only), conversations, shared memory; permissions ai.use and
ai.admin. The Depot Manager and Management roles get ai.use (the Administrator holds every permission). The helper
itself stays OFF until the Administrator enters the AI key and switches it on (System Settings > OSAI).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-09
"""
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.osai import APPEND_ONLY_PG, APPEND_ONLY_SQLITE

revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GIVE = {"CFA_MANAGER": ["ai.use"], "MANAGEMENT": ["ai.use"]}


def upgrade() -> None:
    op.create_table(
        "osai_conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("last_at", sa.DateTime(), nullable=False),
        sa.Column("standins", sa.JSON(), nullable=True),
        sa.Column("history", sa.JSON(), nullable=True),
    )
    op.create_index("ix_osai_conversations_user_id", "osai_conversations", ["user_id"])
    op.create_table(
        "osai_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ts", sa.DateTime(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("username", sa.String(50), nullable=True),
        sa.Column("cfa_ids", sa.JSON(), nullable=True),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("tool", sa.String(60), nullable=True),
        sa.Column("trust", sa.String(10), nullable=True),
        sa.Column("screen", sa.String(200), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("sent", sa.Text(), nullable=True),
        sa.Column("model", sa.String(80), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("flags", sa.JSON(), nullable=True),
        sa.Column("ref_id", sa.Integer(), nullable=True),
    )
    op.create_index("ix_osai_actions_ts", "osai_actions", ["ts"])
    op.create_index("ix_osai_actions_conv", "osai_actions", ["conversation_id"])
    op.create_index("ix_osai_actions_kind", "osai_actions", ["kind"])
    op.create_index("ix_osai_actions_user_id", "osai_actions", ["user_id"])
    op.create_table(
        "osai_facts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fact", sa.Text(), nullable=False),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
    )
    bind = op.get_bind()
    for sql in (APPEND_ONLY_PG if bind.dialect.name == "postgresql" else APPEND_ONLY_SQLITE):
        op.execute(sql)

    roles = sa.table("roles", sa.column("id", sa.Integer), sa.column("code", sa.String),
                     sa.column("permissions", sa.JSON))
    audit = sa.table("audit_logs", sa.column("ts", sa.DateTime), sa.column("username", sa.String),
                     sa.column("action", sa.String), sa.column("module", sa.String), sa.column("record_type", sa.String),
                     sa.column("ref", sa.String), sa.column("new_value", sa.Text), sa.column("reason", sa.Text))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for rid, code, perms in bind.execute(sa.select(roles.c.id, roles.c.code, roles.c.permissions)).all():
        add = [p for p in GIVE.get(code, []) if p not in (perms or [])]
        if add and "*" not in (perms or []):
            bind.execute(roles.update().where(roles.c.id == rid).values(permissions=list(perms or []) + add))
            bind.execute(audit.insert().values(
                ts=now, username="system", action="ROLE_UPDATED", module="ADMIN", record_type="Role", ref=code,
                new_value="added: " + ", ".join(add), reason="v1.10: OSAI Helper (AI agent) for Depot Manager and above"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS osai_actions_no_change ON osai_actions")
        op.execute("DROP FUNCTION IF EXISTS osai_actions_append_only()")
    op.drop_table("osai_facts")
    op.drop_table("osai_actions")
    op.drop_table("osai_conversations")
