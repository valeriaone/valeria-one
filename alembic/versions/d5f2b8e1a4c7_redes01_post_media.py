"""redes01 (v0.81.0): a post carries several photos (up to 10) or one video — posts.media = [{"id": file id, "type": "image"|"video"}].
posts.file_id stays the first photo (every older screen keeps working).

Revision ID: d5f2b8e1a4c7
Revises: c3e7a1f5d9b2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'd5f2b8e1a4c7'
down_revision: Union[str, None] = 'c3e7a1f5d9b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("media", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))


def downgrade() -> None:
    op.drop_column("posts", "media")
