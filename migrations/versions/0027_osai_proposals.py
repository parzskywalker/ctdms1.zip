"""v1.10.2 (AI agent) - OSAI Helper prepares a new transporter with its rate card, or a rate change, for approval.
New table osai_proposals (DRAFT -> SUBMITTED -> APPROVED / REJECTED); nothing reaches the masters before a person
approves. New permission ai.approve (approve what an OSAI agent prepared) for the Depot Manager and Management - the
owner allowed the Depot Manager to approve his own (10 Dec 2026); each self-approval is audited as such.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-10
"""
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GIVE = {"CFA_MANAGER": ["ai.approve"], "MANAGEMENT": ["ai.approve"]}


def upgrade() -> None:
    op.create_table(
        "osai_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("cfa_id", sa.Integer(), sa.ForeignKey("cfas.id"), nullable=True),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.Column("action_id", sa.Integer(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("decided_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
    )
    op.create_index("ix_osai_proposals_created_by_id", "osai_proposals", ["created_by_id"])
    op.create_index("ix_osai_proposals_cfa_id", "osai_proposals", ["cfa_id"])
    op.create_index("ix_osai_proposals_status", "osai_proposals", ["status"])

    bind = op.get_bind()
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
                new_value="added: " + ", ".join(add),
                reason="v1.10.2: approve what the OSAI Helper prepared (new transporter / rate)"))


def downgrade() -> None:
    op.drop_table("osai_proposals")
