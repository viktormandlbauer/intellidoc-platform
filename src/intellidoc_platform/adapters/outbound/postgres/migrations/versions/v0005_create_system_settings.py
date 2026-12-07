"""Create the system settings with ``answer_provider = local`` (diagrams/erd.md, ADR-0010).

Table SYSTEM_SETTING. The default row has no ``updated_by``: no Global Admin set it.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_settings",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name", name="pk_system_settings"),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name="fk_system_settings_updated_by_users"
        ),
        sa.CheckConstraint(
            "name <> 'answer_provider' OR value IN ('local', 'external')",
            name="ck_system_settings_answer_provider",
        ),
    )
    op.execute(
        "INSERT INTO system_settings (name, value, updated_by, updated_at)"
        " VALUES ('answer_provider', 'local', NULL, now())"
    )


def downgrade() -> None:
    op.drop_table("system_settings")
