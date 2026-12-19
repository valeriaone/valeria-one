"""cafe03 (v0.77.0): a café's monthly passes (sold at the register, tied to phone + photo) and loyalty stamps by phone.

Revision ID: f2d8b6c1a9e4
Revises: e1c4a7b9d2f6
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'f2d8b6c1a9e4'
down_revision: Union[str, None] = 'e1c4a7b9d2f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def _biz():
    return sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def _id():
    return sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def upgrade() -> None:
    op.create_table(
        "cafe_passes", _id(), _biz(),
        sa.Column("plan_id", sa.String(12), nullable=False),
        sa.Column("plan_name", sa.String(60), nullable=False),
        sa.Column("free", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("discount_bp", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cooldown_min", sa.Integer(), nullable=False, server_default=sa.text("45")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("photo", sa.LargeBinary()),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("sale_id", _UUID, sa.ForeignKey("pos_sales.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("ends_on >= starts_on AND price_minor >= 0 AND discount_bp BETWEEN 0 AND 10000 AND cooldown_min BETWEEN 0 AND 1440",
                           name=op.f("ck_cafe_passes_ok")),
    )
    op.create_index("ix_cafe_passes_phone", "cafe_passes", ["business_id", "phone", "ends_on"])
    op.create_table(
        "cafe_pass_uses", _id(), _biz(),
        sa.Column("pass_id", _UUID, sa.ForeignKey("cafe_passes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sale_id", _UUID, sa.ForeignKey("pos_sales.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('free','discount')", name=op.f("ck_cafe_pass_uses_kind")),
    )
    op.create_index("ix_cafe_pass_uses_pass", "cafe_pass_uses", ["pass_id", "used_at"])
    op.create_table(
        "cafe_stamps", _id(), _biz(),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("sale_id", _UUID, sa.ForeignKey("pos_sales.id", ondelete="SET NULL")),
        sa.Column("order_id", _UUID, sa.ForeignKey("cafe_orders.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("delta <> 0 AND delta BETWEEN -100 AND 100", name=op.f("ck_cafe_stamps_delta")),
    )
    op.create_index("ix_cafe_stamps_phone", "cafe_stamps", ["business_id", "phone"])


def downgrade() -> None:
    op.drop_index("ix_cafe_stamps_phone", table_name="cafe_stamps")
    op.drop_table("cafe_stamps")
    op.drop_index("ix_cafe_pass_uses_pass", table_name="cafe_pass_uses")
    op.drop_table("cafe_pass_uses")
    op.drop_index("ix_cafe_passes_phone", table_name="cafe_passes")
    op.drop_table("cafe_passes")
