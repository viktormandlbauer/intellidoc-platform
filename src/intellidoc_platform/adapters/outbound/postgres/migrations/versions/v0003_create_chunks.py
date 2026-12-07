"""Create the chunks of the search index and the indexes of the processing pipeline.

Table CHUNK of diagrams/erd.md without its embedding column (ADR-0009): the vector dimension
depends on the embedding model, which is not chosen yet (C-2). A later migration adds
``embedding vector(n)``, ``embedding_model`` and the HNSW index. Also adds the indexes the outbox
relay and the recovery sweep need (ADR-0007).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Trusted extension since PostgreSQL 13: the database owner may create it.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("headings", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("text_search_config", sa.Text(), nullable=False),
        sa.Column("tsv", postgresql.TSVECTOR(), nullable=False),
        sa.Column("tsv_simple", postgresql.TSVECTOR(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_chunks"),
        sa.UniqueConstraint("document_id", "seq", name="uq_chunks_document_id_seq"),
        sa.CheckConstraint("page >= 1", name="ck_chunks_page"),
        sa.CheckConstraint(
            "text_search_config IN ('german', 'english', 'simple')",
            name="ck_chunks_text_search_config",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="fk_chunks_document_id_documents"
        ),
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")
    op.create_index("ix_chunks_tsv_simple", "chunks", ["tsv_simple"], postgresql_using="gin")
    op.create_index(
        "ix_chunks_text_trgm",
        "chunks",
        ["text"],
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )

    op.create_index(
        "ix_documents_processing_started_at",
        "documents",
        ["processing_started_at"],
        postgresql_where=sa.text("processing_status = 'processing'"),
    )
    op.create_index(
        "ix_outbox_jobs_unpublished",
        "outbox_jobs",
        ["enqueue_generation", "document_id"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_index(
        "ix_outbox_jobs_published_at",
        "outbox_jobs",
        ["published_at"],
        postgresql_where=sa.text("published_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_jobs_published_at", table_name="outbox_jobs")
    op.drop_index("ix_outbox_jobs_unpublished", table_name="outbox_jobs")
    op.drop_index("ix_documents_processing_started_at", table_name="documents")
    op.drop_table("chunks")
    # pg_trgm stays: other objects may use it, and dropping it needs no data migration.
