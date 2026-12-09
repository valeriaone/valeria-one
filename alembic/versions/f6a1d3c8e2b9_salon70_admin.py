"""salon70 (v0.70.0): the salon's own admin — checkouts with a stylist per line and tips, commission per person, arrivals.

Revision ID: f6a1d3c8e2b9
Revises: e4b8c2d6a1f3
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'f6a1d3c8e2b9'
down_revision: Union[str, None] = 'e4b8c2d6a1f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def _biz():
    return sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "salon_checkouts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")), _biz(),
        sa.Column("sale_id", _UUID, sa.ForeignKey("pos_sales.id", ondelete="CASCADE"), nullable=False),
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="SET NULL")),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("lines", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("tips", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_salon_checkouts_day", "salon_checkouts", ["business_id", "day"])
    op.create_table(
        "salon_staff_pay",
        sa.Column("staff_id", _UUID, sa.ForeignKey("staff_members.id", ondelete="CASCADE"), primary_key=True), _biz(),
        sa.Column("service_bp", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("product_bp", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("service_bp BETWEEN 0 AND 10000 AND product_bp BETWEEN 0 AND 10000", name=op.f("ck_salon_staff_pay_bp")),
    )
    op.create_table(
        "salon_arrivals",
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), primary_key=True), _biz(),
        sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("salon_arrivals")
    op.drop_table("salon_staff_pay")
    op.drop_index("ix_salon_checkouts_day", table_name="salon_checkouts")
    op.drop_table("salon_checkouts")
