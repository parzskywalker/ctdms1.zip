"""v1.9 - Plain labels (owner, 30 Nov): an invoice can print its case labels without the Tulsyan name and logo.
Empty = follow the Settings rule (labels.plain_rules), True / False = chosen on Labels to Print.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("invoices") as b:
        b.add_column(sa.Column("plain_labels", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("invoices") as b:
        b.drop_column("plain_labels")
