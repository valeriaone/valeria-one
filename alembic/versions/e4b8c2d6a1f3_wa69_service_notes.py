"""wa69 (v0.69.0): what was done at each visit (formula, colour, shape…), so the salon remembers; touch-up rhythm.

Revision ID: e4b8c2d6a1f3
Revises: c9e5f3b1a7d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'e4b8c2d6a1f3'
down_revision: Union[str, None] = 'c9e5f3b1a7d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "service_notes",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE")),
        sa.Column("category", sa.String(60), nullable=False, server_default=""),
        sa.Column("fields", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("reaction", sa.String(300), nullable=False, server_default=""),
        sa.Column("by", sa.String(100), nullable=False, server_default=""),
        sa.Column("touch_up_days", sa.Integer()),
        sa.Column("touch_up_sent", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("appointment_id", name="uq_service_notes_appt"),
    )
    op.create_index("ix_service_notes_contact", "service_notes", ["business_id", "contact_id"])


def downgrade() -> None:
    op.drop_index("ix_service_notes_contact", table_name="service_notes")
    op.drop_table("service_notes")
