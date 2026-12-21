"""payroll01 (v0.82.0): a salon's payroll and the checks around the money — daily pay per person, the weekly pay sheet
(approved, then paid), advances, the card terminal's day total against the register, the client's receipt. Additive.

Revision ID: e6a9c2f4b8d1
Revises: d5f2b8e1a4c7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = 'e6a9c2f4b8d1'
down_revision: Union[str, None] = 'd5f2b8e1a4c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id():
    return sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _biz():
    return sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def _ts(n="created_at"):
    return sa.Column(n, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.add_column("salon_staff_pay", sa.Column("daily_minor", sa.BigInteger()))
    op.create_table("salon_payroll", _id(), _biz(),
        sa.Column("staff_id", pg.UUID(as_uuid=True), sa.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("days_clocked", sa.Integer(), nullable=False),
        sa.Column("days_reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("daily_minor", sa.BigInteger(), nullable=False),
        sa.Column("services_minor", sa.BigInteger(), nullable=False),
        sa.Column("service_bp", sa.Integer(), nullable=False),
        sa.Column("commission_minor", sa.BigInteger(), nullable=False),
        sa.Column("tips_minor", sa.BigInteger(), nullable=False),
        sa.Column("advances_minor", sa.BigInteger(), nullable=False),
        sa.Column("gross_minor", sa.BigInteger(), nullable=False),
        sa.Column("net_minor", sa.BigInteger(), nullable=False),
        sa.Column("approved_by", sa.String(100), nullable=False),
        _ts("approved_at"),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("paid_by", sa.String(100), nullable=False, server_default=""),
        sa.Column("paid_how", sa.String(20), nullable=False, server_default=""),
        sa.Column("book_entry_id", pg.UUID(as_uuid=True), sa.ForeignKey("book_entries.id", ondelete="SET NULL")),
        sa.UniqueConstraint("staff_id", "week_start", name="uq_salon_payroll_week"))
    op.create_index("ix_salon_payroll_week", "salon_payroll", ["business_id", "week_start"])
    op.create_table("salon_advances", _id(), _biz(),
        sa.Column("staff_id", pg.UUID(as_uuid=True), sa.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("book_entry_id", pg.UUID(as_uuid=True), sa.ForeignKey("book_entries.id", ondelete="SET NULL")),
        sa.Column("payroll_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_payroll.id", ondelete="SET NULL")),
        sa.Column("created_by", sa.String(100), nullable=False),
        _ts(),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        sa.Column("void_reason", sa.String(300), nullable=False, server_default=""),
        sa.CheckConstraint("amount_minor > 0", name="amount"))
    op.create_index("ix_salon_advances_staff", "salon_advances", ["business_id", "staff_id"])
    op.create_table("salon_card_checks",
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("terminal_minor", sa.BigInteger(), nullable=False),
        sa.Column("register_minor", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("by", sa.String(100), nullable=False),
        _ts("updated_at"))
    op.create_table("salon_receipts",
        sa.Column("checkout_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_checkouts.id", ondelete="CASCADE"), primary_key=True),
        _biz(),
        sa.Column("contact_id", pg.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("channel", sa.String(20), nullable=False, server_default=""),
        sa.Column("why", sa.String(60), nullable=False, server_default=""),
        _ts(),
        sa.Column("sent_at", sa.DateTime(timezone=True)))
    op.create_index("ix_salon_receipts_status", "salon_receipts", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_salon_receipts_status", "salon_receipts")
    op.drop_table("salon_receipts")
    op.drop_table("salon_card_checks")
    op.drop_index("ix_salon_advances_staff", "salon_advances")
    op.drop_table("salon_advances")
    op.drop_index("ix_salon_payroll_week", "salon_payroll")
    op.drop_table("salon_payroll")
    op.drop_column("salon_staff_pay", "daily_minor")
