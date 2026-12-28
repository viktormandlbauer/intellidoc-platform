"""Add the source text of extracted values (diagrams/erd.md, ADR-0019, rule 5).

Column FIELD_VALUE.source_text: the value as it is written in the document, so the PDF viewer
can highlight it. Values extracted before this revision have none until they are extracted again.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("field_values", sa.Column("source_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("field_values", "source_text")
