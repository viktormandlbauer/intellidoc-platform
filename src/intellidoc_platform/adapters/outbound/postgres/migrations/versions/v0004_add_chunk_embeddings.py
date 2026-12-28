"""Add the embedding of each chunk and its HNSW index (ADR-0009, ADR-0014).

``embedding vector(1024)`` holds the BAAI/bge-m3 vector, ``embedding_model`` the model that
produced it. Both are empty for chunks indexed before this migration; those documents are found
only lexically until they are reprocessed (ADR-0009).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # pgvector ships with the database image (compose.yaml).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("chunks", sa.Column("embedding", VECTOR(1024), nullable=True))
    op.add_column("chunks", sa.Column("embedding_model", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_chunks_embedding_model",
        "chunks",
        "(embedding IS NULL) = (embedding_model IS NULL)",
    )
    op.create_index(
        "ix_chunks_embedding",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_embedding", table_name="chunks")
    op.drop_constraint("ck_chunks_embedding_model", "chunks", type_="check")
    op.drop_column("chunks", "embedding_model")
    op.drop_column("chunks", "embedding")
    op.execute("DROP EXTENSION IF EXISTS vector")
