"""salon71 (v0.71.0): before/after photos of a client; consents signed on the client's phone; a checkout paid only by a package.

Revision ID: a2c7e9f4b1d6
Revises: f6a1d3c8e2b9
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'a2c7e9f4b1d6'
down_revision: Union[str, None] = 'f6a1d3c8e2b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def _base():
    return [sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
            sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "salon_photos", *_base(),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="SET NULL")),
        sa.Column("label", sa.String(10), nullable=False, server_default=""),
        sa.Column("mime", sa.String(40), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "salon_consents", *_base(),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("token", sa.String(64), nullable=False, unique=True),
        sa.Column("signed_name", sa.String(200)),
        sa.Column("signed_at", sa.DateTime(timezone=True)),
        sa.Column("signed_ip", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


    op.alter_column("salon_checkouts", "sale_id", nullable=True)     # a visit paid only with a package session has no sale


def downgrade() -> None:
    op.execute("DELETE FROM salon_checkouts WHERE sale_id IS NULL")
    op.alter_column("salon_checkouts", "sale_id", nullable=False)
    op.drop_table("salon_consents")
    op.drop_table("salon_photos")
