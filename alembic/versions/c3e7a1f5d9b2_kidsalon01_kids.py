"""kidsalon01 (v0.80.0): a kids' salon — children under the parent, the child of each visit, the Club Kool stamp ledger. Additive.

Revision ID: c3e7a1f5d9b2
Revises: b4f1e8d3c7a2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = 'c3e7a1f5d9b2'
down_revision: Union[str, None] = 'b4f1e8d3c7a2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table("salon_kids",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", pg.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("birthday", sa.Date()),
        sa.Column("likes", sa.Text(), nullable=False, server_default=""),
        sa.Column("sensitivity", sa.Text(), nullable=False, server_default=""),
        sa.Column("allergies", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_salon_kids_contact", "salon_kids", ["business_id", "contact_id"])
    op.create_table("salon_visit_kids",
        sa.Column("appointment_id", pg.UUID(as_uuid=True), sa.ForeignKey("appointments.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kid_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_kids.id", ondelete="CASCADE"), nullable=False))
    op.create_table("salon_kidcard",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", pg.UUID(as_uuid=True), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", pg.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("checkout_id", pg.UUID(as_uuid=True), sa.ForeignKey("salon_checkouts.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_salon_kidcard_contact", "salon_kidcard", ["business_id", "contact_id"])


def downgrade() -> None:
    op.drop_index("ix_salon_kidcard_contact", "salon_kidcard")
    op.drop_table("salon_kidcard")
    op.drop_table("salon_visit_kids")
    op.drop_index("ix_salon_kids_contact", "salon_kids")
    op.drop_table("salon_kids")
