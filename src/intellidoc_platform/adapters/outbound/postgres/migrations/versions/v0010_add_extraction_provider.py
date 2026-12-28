"""Add the system setting ``extraction_provider = local`` (diagrams/erd.md, ADR-0021).

Extraction keeps using the local model until a Global Admin enables the external provider for
it, independently of ``answer_provider``. The default row has no ``updated_by``.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_system_settings_extraction_provider",
        "system_settings",
        "name <> 'extraction_provider' OR value IN ('local', 'external')",
    )
    op.execute(
        "INSERT INTO system_settings (name, value, updated_by, updated_at)"
        " VALUES ('extraction_provider', 'local', NULL, now())"
    )


def downgrade() -> None:
    op.execute("DELETE FROM system_settings WHERE name = 'extraction_provider'")
    op.drop_constraint("ck_system_settings_extraction_provider", "system_settings", type_="check")
