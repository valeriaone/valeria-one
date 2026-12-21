"""payroll01 (v0.82.0): the client's 1–5 ⭐ rating of a paid visit (link on the receipt) — kept per visit and per stylist. Additive.

Revision ID: f1c8d3a7e2b5
Revises: e6a9c2f4b8d1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = 'f1c8d3a7e2b5'
down_revision: Union[str, None] = 'e6a9c2f4b8d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table("salon_ratings",
        sa.Column("checkout_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_checkouts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", pg.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("token", sa.String(40), nullable=False, unique=True),
        sa.Column("staff_ids", pg.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("stars", sa.Integer()),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("rated_at", sa.DateTime(timezone=True)),
        sa.Column("google_at", sa.DateTime(timezone=True)),
        sa.Column("alerted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.CheckConstraint("stars IS NULL OR stars BETWEEN 1 AND 5", name="stars"))
    op.create_index("ix_salon_ratings_rated", "salon_ratings", ["business_id", "rated_at"])


def downgrade() -> None:
    op.drop_index("ix_salon_ratings_rated", "salon_ratings")
    op.drop_table("salon_ratings")
