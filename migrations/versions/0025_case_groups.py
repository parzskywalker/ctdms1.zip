"""v1.9 step 3 - club invoices into shared cartons: case_groups table, invoices.case_group_id, dispatch_cases.group_id.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "case_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("lead_invoice_id", sa.Integer(), nullable=False),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_case_groups_customer_id", "case_groups", ["customer_id"])
    with op.batch_alter_table("invoices") as b:
        b.add_column(sa.Column("case_group_id", sa.Integer(), nullable=True))
        b.create_index("ix_invoices_case_group_id", ["case_group_id"])
    with op.batch_alter_table("dispatch_cases") as b:
        b.add_column(sa.Column("group_id", sa.Integer(), nullable=True))
        b.create_index("ix_dispatch_cases_group_id", ["group_id"])


def downgrade() -> None:
    with op.batch_alter_table("dispatch_cases") as b:
        b.drop_index("ix_dispatch_cases_group_id")
        b.drop_column("group_id")
    with op.batch_alter_table("invoices") as b:
        b.drop_index("ix_invoices_case_group_id")
        b.drop_column("case_group_id")
    op.drop_index("ix_case_groups_customer_id", table_name="case_groups")
    op.drop_table("case_groups")
