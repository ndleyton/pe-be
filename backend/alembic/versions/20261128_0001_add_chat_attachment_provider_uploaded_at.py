"""add provider upload time to chat attachments

Revision ID: 20261128_0001
Revises: 20261117_0001
Create Date: 2026-11-28 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261128_0001"
down_revision: Union[str, None] = "20261117_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns("chat_attachments")}


def upgrade() -> None:
    if "provider_uploaded_at" not in _columns():
        op.add_column(
            "chat_attachments",
            sa.Column("provider_uploaded_at", sa.DateTime(timezone=True)),
        )


def downgrade() -> None:
    if "provider_uploaded_at" in _columns():
        op.drop_column("chat_attachments", "provider_uploaded_at")
