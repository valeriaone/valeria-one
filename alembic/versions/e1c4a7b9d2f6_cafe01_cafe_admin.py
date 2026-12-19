"""cafe01 (v0.76.0): a café's own admin — the menu (categories, items with sizes / hot-cold / extras, photos), orders from the
website, WhatsApp or the counter, and the register (cash, card, transfer) on the business's existing pos_sales.

Revision ID: e1c4a7b9d2f6
Revises: d7a3f1c9e5b2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'e1c4a7b9d2f6'
down_revision: Union[str, None] = 'd7a3f1c9e5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def _biz():
    return sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "cafe_menus",
        sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("data", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "cafe_photos",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("mime", sa.String(40), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "cafe_orders",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(12), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="nuevo"),
        sa.Column("pay", sa.String(14), nullable=False),
        sa.Column("paid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sale_id", _UUID, sa.ForeignKey("pos_sales.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("phone", sa.String(30), nullable=False, server_default=""),
        sa.Column("detail", sa.String(300), nullable=False, server_default=""),
        sa.Column("lines", postgresql.JSONB(), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("free_minor", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("ref_minor", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("cash_given_minor", sa.BigInteger()),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("business_id", "number", name="uq_cafe_order_number"),
        sa.CheckConstraint("source IN ('web','whatsapp','counter')", name=op.f("ck_cafe_orders_source")),
        sa.CheckConstraint("mode IN ('llevar','sala','entrega')", name=op.f("ck_cafe_orders_mode")),
        sa.CheckConstraint("status IN ('nuevo','preparando','listo','entregado','cancelado')", name=op.f("ck_cafe_orders_status")),
        sa.CheckConstraint("pay IN ('efectivo','tarjeta','transferencia')", name=op.f("ck_cafe_orders_pay")),
        sa.CheckConstraint("total_minor >= 0 AND subtotal_minor >= 0 AND free_minor >= 0 AND fee_minor >= 0 AND ref_minor >= 0",
                           name=op.f("ck_cafe_orders_amounts")),
    )
    op.create_index("ix_cafe_orders_day", "cafe_orders", ["business_id", "day", "status"])


def downgrade() -> None:
    op.drop_index("ix_cafe_orders_day", table_name="cafe_orders")
    op.drop_table("cafe_orders")
    op.drop_table("cafe_photos")
    op.drop_table("cafe_menus")
