"""facial01 (v0.68.0): skin questionnaire, prep card, the owner's products, health-data access log.

Revision ID: b7d4e2a9c6f1
Revises: a3c7e1f9b5d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'b7d4e2a9c6f1'
down_revision: Union[str, None] = 'a3c7e1f9b5d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)
_JSON = postgresql.JSONB()


def _id():
    return sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _biz():
    return sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)


def _ts(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


# kit01 rule: a new menu tool freezes how «used» is judged and pins it ON where data already exists (nowhere at release:
# the facial prep is switched on by the owner, so this pins nobody today; the copy keeps the rule checkable)
USES = {
    "facial": ["SELECT 1 FROM businesses x WHERE x.id = b.id AND x.features->>'facial_prep' = 'true'"],
}


def pin_statements() -> list[str]:
    return [f"UPDATE businesses b SET tools = b.tools || jsonb_build_object('{key}', true) WHERE EXISTS({' UNION ALL '.join(uses)})"
            for key, uses in USES.items()]


def upgrade() -> None:
    for sql in pin_statements():
        op.execute(sql)
    op.create_table(
        "facial_products", _id(), _biz(),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("brand", sa.String(120), nullable=False, server_default=""),
        sa.Column("slots", _JSON, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("tags", _JSON, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("default_for", _JSON, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        _ts(),
    )
    op.create_table(
        "skin_forms", _id(), _biz(),
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", _UUID, sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("token", sa.String(64), nullable=False, unique=True),
        sa.Column("focus", sa.String(40), nullable=False, server_default=""),
        sa.Column("upgrades", _JSON, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("event_date", sa.Date()),
        sa.Column("answers", sa.Text()),
        sa.Column("consent_at", sa.DateTime(timezone=True)),
        sa.Column("consent_version", sa.String(20)),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminded", sa.Integer(), nullable=False, server_default="0"),
        _ts(),
        sa.UniqueConstraint("appointment_id", name="uq_skin_forms_appt"),
    )
    op.create_table(
        "prep_plans", _id(), _biz(),
        sa.Column("appointment_id", _UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rules_version", sa.Integer(), nullable=False),
        sa.Column("plan", sa.Text(), nullable=False),
        sa.Column("status", sa.String(14), nullable=False, server_default="ok"),
        sa.Column("track", sa.String(12), nullable=False, server_default=""),
        sa.Column("tray_done", _JSON, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("overrides", sa.Text()),
        sa.Column("visit_notes", sa.Text()),
        sa.Column("interval_weeks", sa.Integer()),
        sa.Column("next_date", sa.Date()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        _ts(), _ts("updated_at"),
        sa.CheckConstraint("status IN ('ok','needs_review')", name=op.f("ck_prep_plans_status")),
        sa.UniqueConstraint("appointment_id", name="uq_prep_plans_appt"),
    )
    op.create_table(
        "health_access", _id(), _biz(),
        sa.Column("user_id", _UUID),
        sa.Column("contact_id", _UUID),
        sa.Column("what", sa.String(40), nullable=False),
        _ts(),
    )
    op.create_index("ix_health_access_biz", "health_access", ["business_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_health_access_biz", table_name="health_access")
    op.drop_table("health_access")
    op.drop_table("prep_plans")
    op.drop_table("skin_forms")
    op.drop_table("facial_products")
