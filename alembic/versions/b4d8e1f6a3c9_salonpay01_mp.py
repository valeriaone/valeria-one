"""salonpay01 (v0.72.0): money that came into the salon's own Mercado Pago outside Valeria's links (Tap to Pay on her iPhone…).

Revision ID: b4d8e1f6a3c9
Revises: a2c7e9f4b1d6
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'b4d8e1f6a3c9'
down_revision: Union[str, None] = 'a2c7e9f4b1d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "salon_mp_payments",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mp_id", sa.String(40), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False, server_default=""),
        sa.Column("last4", sa.String(4)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("business_id", "mp_id", name="uq_salon_mp_payment"),
    )
    op.create_index("ix_salon_mp_payments_paid", "salon_mp_payments", ["business_id", "paid_at"])


def downgrade() -> None:
    op.drop_index("ix_salon_mp_payments_paid", table_name="salon_mp_payments")
    op.drop_table("salon_mp_payments")
