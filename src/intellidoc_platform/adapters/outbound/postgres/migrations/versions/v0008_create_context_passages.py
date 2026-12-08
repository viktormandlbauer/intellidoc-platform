"""Create the single passages of saved contexts (diagrams/erd.md, ADR-0017, rule 9).

Table CONTEXT_PASSAGE: a context selects chunks by ID. A row goes away with its chunk (ON DELETE
CASCADE) when the document's chunks are replaced.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "context_passages",
        sa.Column("context_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("context_id", "chunk_id", name="pk_context_passages"),
        sa.ForeignKeyConstraint(
            ["context_id"], ["contexts.id"], name="fk_context_passages_context_id_contexts"
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name="fk_context_passages_chunk_id_chunks",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_context_passages_chunk_id", "context_passages", ["chunk_id"])


def downgrade() -> None:
    op.drop_index("ix_context_passages_chunk_id", table_name="context_passages")
    op.drop_table("context_passages")
