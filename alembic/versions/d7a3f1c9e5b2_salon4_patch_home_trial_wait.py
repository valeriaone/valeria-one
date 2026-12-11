"""salon4 (v0.74.0): patch test 48 h before, visits at the client's place, bridal/event trial, a day's waiting list.

Revision ID: d7a3f1c9e5b2
Revises: c5e9a2d7f4b1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'd7a3f1c9e5b2'
down_revision: Union[str, None] = 'c5e9a2d7f4b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def _biz():
    return sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "salon_service_opts",
        sa.Column("service_id", _UUID, sa.ForeignKey("booking_services.id", ondelete="CASCADE"), primary_key=True),
        _biz(),
        sa.Column("patch_test", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("home", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("trial", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_table(
        "salon_patch_tests",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("done_on", sa.Date(), nullable=False),
        sa.Column("result", sa.String(10), nullable=False),
        sa.Column("product", sa.String(160), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("result IN ('ok','reaccion')", name=op.f("ck_salon_patch_tests_result")),
    )
    op.create_index("ix_salon_patch_tests_contact", "salon_patch_tests", ["business_id", "contact_id"])
    op.create_table(
        "salon_visit_extras",
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), primary_key=True),
        _biz(),
        sa.Column("home_address", sa.String(300)),
        sa.Column("travel_minor", sa.BigInteger()),
        sa.Column("travel_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("travel_blocks", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("trial_of", _UUID, sa.ForeignKey("appointments.id", ondelete="SET NULL")),
        sa.Column("patch_asked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("travel_minor IS NULL OR travel_minor >= 0", name=op.f("ck_salon_visit_extras_travel_minor")),
        sa.CheckConstraint("travel_minutes BETWEEN 0 AND 240", name=op.f("ck_salon_visit_extras_travel_minutes")),
    )
    op.create_table(
        "salon_waitlist",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _biz(),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("service_id", _UUID, sa.ForeignKey("booking_services.id", ondelete="CASCADE"), nullable=False),
        sa.Column("staff_id", _UUID, sa.ForeignKey("staff_members.id", ondelete="SET NULL")),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("part", sa.String(8), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="waiting"),
        sa.Column("told_at", sa.DateTime(timezone=True)),
        sa.Column("channel", sa.String(20)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("part IN ('','manana','tarde')", name=op.f("ck_salon_waitlist_part")),
        sa.CheckConstraint("status IN ('waiting','told','unreachable','removed')", name=op.f("ck_salon_waitlist_status")),
    )
    op.create_index("ix_salon_waitlist_day", "salon_waitlist", ["business_id", "day", "status"])


def downgrade() -> None:
    op.drop_index("ix_salon_waitlist_day", table_name="salon_waitlist")
    op.drop_table("salon_waitlist")
    op.drop_table("salon_visit_extras")
    op.drop_index("ix_salon_patch_tests_contact", table_name="salon_patch_tests")
    op.drop_table("salon_patch_tests")
    op.drop_table("salon_service_opts")
