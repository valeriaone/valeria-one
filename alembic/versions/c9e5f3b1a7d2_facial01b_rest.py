"""facial01b (v0.68.0): reminders, after-care and rebooking marks, packages, the minor's guardian.

Revision ID: c9e5f3b1a7d2
Revises: b7d4e2a9c6f1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'c9e5f3b1a7d2'
down_revision: Union[str, None] = 'b7d4e2a9c6f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("prep_plans", sa.Column("aftercare_at", sa.DateTime(timezone=True)))
    op.add_column("prep_plans", sa.Column("rebook_n", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("prep_plans", sa.Column("package_id", _UUID))
    op.create_table(
        "facial_packages",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("sessions_total", sa.Integer(), nullable=False),
        sa.Column("sessions_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("price_minor", sa.BigInteger()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("sessions_total BETWEEN 1 AND 50", name=op.f("ck_facial_packages_total")),
        sa.CheckConstraint("sessions_used BETWEEN 0 AND sessions_total", name=op.f("ck_facial_packages_used")),
    )
    op.create_index("ix_facial_packages_contact", "facial_packages", ["business_id", "contact_id"])


def downgrade() -> None:
    op.drop_index("ix_facial_packages_contact", table_name="facial_packages")
    op.drop_table("facial_packages")
    op.drop_column("prep_plans", "package_id")
    op.drop_column("prep_plans", "rebook_n")
    op.drop_column("prep_plans", "aftercare_at")
