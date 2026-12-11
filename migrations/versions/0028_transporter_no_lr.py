"""v1.10.8 - transporters.no_lr: the transporter delivers without an LR/bilty (e.g. Local raipur); its invoices never
wait in LR Pending. It stays a normal transporter in every picker.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("transporters") as b:
        b.add_column(sa.Column("no_lr", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("transporters") as b:
        b.drop_column("no_lr")
