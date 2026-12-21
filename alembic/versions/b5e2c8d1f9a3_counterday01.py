"""counterday01 (v0.84.0): the counter's day — the walk-in list (every child who walks in is written down) and breaks
(lunch is not a red flag). Additive.

Revision ID: b5e2c8d1f9a3
Revises: a3d9e7c1b6f4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = 'b5e2c8d1f9a3'
down_revision: Union[str, None] = 'a3d9e7c1b6f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table("salon_walkins",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("child", sa.String(120), nullable=False, server_default=""),
        sa.Column("phone", sa.String(40), nullable=False, server_default=""),
        sa.Column("contact_id", pg.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("staff_id", pg.UUID(as_uuid=True), sa.ForeignKey("staff_members.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(10), nullable=False, server_default="waiting"),
        sa.Column("checkout_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_checkouts.id", ondelete="SET NULL")),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("ended_by", sa.String(100), nullable=False, server_default=""),
        sa.CheckConstraint("status IN ('waiting','serving','done','left')", name="status"))
    op.create_index("ix_salon_walkins_day", "salon_walkins", ["business_id", "day"])
    op.create_table("salon_breaks",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("staff_id", pg.UUID(as_uuid=True), sa.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True)))
    op.create_index("ix_salon_breaks_staff", "salon_breaks", ["business_id", "staff_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_salon_breaks_staff", "salon_breaks")
    op.drop_table("salon_breaks")
    op.drop_index("ix_salon_walkins_day", "salon_walkins")
    op.drop_table("salon_walkins")
