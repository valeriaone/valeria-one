"""counter01 (v0.83.0): the salon's counter («Mostrador») on a shared iPad — each person's PIN and what the owner lets her
see, the devices that are the counter, the photo taken at clock-in/out. Additive.

Revision ID: a3d9e7c1b6f4
Revises: f1c8d3a7e2b5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = 'a3d9e7c1b6f4'
down_revision: Union[str, None] = 'f1c8d3a7e2b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _biz():
    return sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table("salon_counter_staff",
        sa.Column("staff_id", pg.UUID(as_uuid=True), sa.ForeignKey("staff_members.id", ondelete="CASCADE"), primary_key=True),
        _biz(),
        sa.Column("pin_hash", sa.String(200)),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("perms", pg.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("discount_bp", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("discount_bp BETWEEN 0 AND 10000", name="discount"))
    op.create_table("salon_counters",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.create_table("salon_clock_photos",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("entry_id", pg.UUID(as_uuid=True), sa.ForeignKey("clock_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(3), nullable=False),
        sa.Column("mime", sa.String(40), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('in','out')", name="kind"))
    op.create_index("ix_salon_clock_photos_entry", "salon_clock_photos", ["entry_id"])


def downgrade() -> None:
    op.drop_index("ix_salon_clock_photos_entry", "salon_clock_photos")
    op.drop_table("salon_clock_photos")
    op.drop_table("salon_counters")
    op.drop_table("salon_counter_staff")
