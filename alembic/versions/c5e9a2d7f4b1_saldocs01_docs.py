"""saldocs01 (v0.73.0): Documentos in the salon admin — the salon's papers (file or link), for the whole team or the owner only.

Revision ID: c5e9a2d7f4b1
Revises: b4d8e1f6a3c9
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'c5e9a2d7f4b1'
down_revision: Union[str, None] = 'b4d8e1f6a3c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "salon_docs",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("business_id", _UUID, sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("folder", sa.String(20), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("team", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("url", sa.String(1000)),
        sa.Column("filename", sa.String(160), nullable=False, server_default=""),
        sa.Column("mime", sa.String(100), nullable=False, server_default=""),
        sa.Column("size", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("data", sa.LargeBinary()),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("folder IN ('protocolos','proveedores','equipo','clientas','otros')", name=op.f("ck_salon_docs_folder")),
        sa.CheckConstraint("(url IS NULL) <> (data IS NULL)", name=op.f("ck_salon_docs_file_or_link")),
    )
    op.create_index("ix_salon_docs_biz", "salon_docs", ["business_id", "folder"])


def downgrade() -> None:
    op.drop_index("ix_salon_docs_biz", table_name="salon_docs")
    op.drop_table("salon_docs")
