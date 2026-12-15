"""v1.11.1 - case label style per depot (cfas.label_style: EN Tulsyan + English, HI Tulsyan + Hindi, PEN / PHI Plain +
English / Hindi; chosen in Settings) and a Hindi name on customers, locations and transporters (blank = written
automatically by sound from the English name).

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-15
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("cfas") as b:
        b.add_column(sa.Column("label_style", sa.String(4), nullable=False, server_default="EN"))
    with op.batch_alter_table("customers") as b:
        b.add_column(sa.Column("name_hi", sa.String(200), nullable=True))
    with op.batch_alter_table("locations") as b:
        b.add_column(sa.Column("name_hi", sa.String(160), nullable=True))
    with op.batch_alter_table("transporters") as b:
        b.add_column(sa.Column("name_hi", sa.String(160), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("transporters") as b:
        b.drop_column("name_hi")
    with op.batch_alter_table("locations") as b:
        b.drop_column("name_hi")
    with op.batch_alter_table("customers") as b:
        b.drop_column("name_hi")
    with op.batch_alter_table("cfas") as b:
        b.drop_column("label_style")
