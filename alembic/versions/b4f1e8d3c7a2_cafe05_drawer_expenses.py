"""cafe05 (v0.78.0): an expense paid with cash from the register's drawer is marked, so the day close expects less cash.

Revision ID: b4f1e8d3c7a2
Revises: f2d8b6c1a9e4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b4f1e8d3c7a2'
down_revision: Union[str, None] = 'f2d8b6c1a9e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("book_entries", sa.Column("from_drawer", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("book_entries", "from_drawer")
