"""v1.9 step 2 - Loading: cartons are scanned into a vehicle while it is loaded; the scanned invoices become one gatepass.

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "loadings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cfa_id", sa.Integer(), sa.ForeignKey("cfas.id"), nullable=False),
        sa.Column("vehicle_no", sa.String(20), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="OPEN"),
        sa.Column("slip_id", sa.Integer(), sa.ForeignKey("dispatch_slips.id"), nullable=True),
        sa.Column("short_ids", sa.JSON(), nullable=True),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_loadings_cfa_id", "loadings", ["cfa_id"])
    op.create_index("ix_loadings_status", "loadings", ["status"])
    with op.batch_alter_table("dispatch_cases") as b:
        b.add_column(sa.Column("loading_id", sa.Integer(), sa.ForeignKey("loadings.id", name="fk_dispatch_cases_loading"),
                               nullable=True))
        b.add_column(sa.Column("loaded_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("left_loading_id", sa.Integer(), nullable=True))
        b.create_index("ix_dispatch_cases_loading_id", ["loading_id"])


def downgrade() -> None:
    with op.batch_alter_table("dispatch_cases") as b:
        b.drop_index("ix_dispatch_cases_loading_id")
        b.drop_column("left_loading_id")
        b.drop_column("loaded_at")
        b.drop_column("loading_id")
    op.drop_index("ix_loadings_status", "loadings")
    op.drop_index("ix_loadings_cfa_id", "loadings")
    op.drop_table("loadings")
