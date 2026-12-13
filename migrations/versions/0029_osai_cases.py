"""v1.11.0 (Junior 2.0, phase 0.1) - osai_cases: CTDMS Junior's memory of answered questions and how they ended.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "osai_cases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("cfa_id", sa.Integer(), sa.ForeignKey("cfas.id")),
        sa.Column("screen", sa.String(200)),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text()),
        sa.Column("correction", sa.Text()),
        sa.Column("tools", sa.JSON()),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("tokens_in", sa.Integer()),
        sa.Column("signals", sa.JSON()),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(10), nullable=False, server_default="NEW"),
        sa.Column("decided_by_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("decided_at", sa.DateTime()),
        sa.Column("version", sa.String(20)),
        sa.Column("question_id", sa.Integer()),
        sa.Column("answer_id", sa.Integer()),
    )
    op.create_index("ix_osai_cases_created_at", "osai_cases", ["created_at"])
    op.create_index("ix_osai_cases_user_id", "osai_cases", ["user_id"])
    op.create_index("ix_osai_cases_status", "osai_cases", ["status"])
    op.create_index("ix_osai_cases_answer_id", "osai_cases", ["answer_id"])


def downgrade() -> None:
    op.drop_table("osai_cases")
