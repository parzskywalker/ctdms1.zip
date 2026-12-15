"""v1.11.1 - English / Hindi case labels per invoice, switched on Labels to Print next to Tulsyan / Plain
(invoices.label_hindi: None = the depot's Case Label Style, True / False = chosen).

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("invoices") as b:
        b.add_column(sa.Column("label_hindi", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("invoices") as b:
        b.drop_column("label_hindi")
