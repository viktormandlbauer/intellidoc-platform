"""Create repositories, memberships, documents and the outbox (diagrams/erd.md).

Tables REPOSITORY, REPOSITORY_MEMBERSHIP, DOCUMENT and OUTBOX_JOB.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_repositories"),
    )
    op.create_index(
        "uq_repositories_name_lower_active",
        "repositories",
        [sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("active"),
    )

    op.create_table(
        "repository_memberships",
        sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("repository_id", "user_id", name="pk_repository_memberships"),
        sa.CheckConstraint(
            "role IN ('repo_admin', 'contributor', 'reader')",
            name="ck_repository_memberships_role",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            name="fk_repository_memberships_repository_id_repositories",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_repository_memberships_user_id_users"
        ),
    )
    op.create_index("ix_repository_memberships_user_id", "repository_memberships", ["user_id"])

    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("uploader_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("processing_status", sa.Text(), nullable=False),
        sa.Column("enqueue_generation", sa.Integer(), nullable=False),
        sa.Column("processing_attempt", sa.Integer(), nullable=False),
        sa.Column("recovery_count", sa.Integer(), nullable=False),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_step", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.CheckConstraint(
            "processing_status IN ('pending', 'processing', 'indexed', 'failed')",
            name="ck_documents_processing_status",
        ),
        sa.CheckConstraint("size_bytes >= 0", name="ck_documents_size_bytes"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_documents_sha256"),
        sa.CheckConstraint("enqueue_generation >= 1", name="ck_documents_enqueue_generation"),
        sa.ForeignKeyConstraint(
            ["repository_id"], ["repositories.id"], name="fk_documents_repository_id_repositories"
        ),
        sa.ForeignKeyConstraint(
            ["uploader_id"], ["users.id"], name="fk_documents_uploader_id_users"
        ),
    )
    op.create_index(
        "ix_documents_repository_id_uploaded_at",
        "documents",
        ["repository_id", "uploaded_at"],
        postgresql_where=sa.text("active"),
    )

    op.create_table(
        "outbox_jobs",
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enqueue_generation", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("document_id", "enqueue_generation", name="pk_outbox_jobs"),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="fk_outbox_jobs_document_id_documents"
        ),
    )


def downgrade() -> None:
    op.drop_table("outbox_jobs")
    op.drop_index("ix_documents_repository_id_uploaded_at", table_name="documents")
    op.drop_table("documents")
    op.drop_index("ix_repository_memberships_user_id", table_name="repository_memberships")
    op.drop_table("repository_memberships")
    op.drop_index("uq_repositories_name_lower_active", table_name="repositories")
    op.drop_table("repositories")
