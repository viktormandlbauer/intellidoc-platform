"""Create extraction templates, document extractions and field values (diagrams/erd.md,
ADR-0019).

Tables EXTRACTION_TEMPLATE, REPOSITORY_TEMPLATE, DOCUMENT_EXTRACTION and FIELD_VALUE; a default
template per repository; job kinds in the outbox (existing rows are processing jobs); chunk kinds
(existing chunks are text chunks).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "extraction_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("fields", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_extraction_templates"),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            name="fk_extraction_templates_repository_id_repositories",
        ),
        sa.CheckConstraint("version >= 1", name="ck_extraction_templates_version"),
    )
    op.create_index(
        "uq_extraction_templates_name_lower_active",
        "extraction_templates",
        [
            sa.text("coalesce(repository_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            sa.text("lower(name)"),
        ],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    op.add_column(
        "repositories",
        sa.Column("default_template_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_repositories_default_template_id_extraction_templates",
        "repositories",
        "extraction_templates",
        ["default_template_id"],
        ["id"],
    )
    op.create_table(
        "repository_templates",
        sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("repository_id", "template_id", name="pk_repository_templates"),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            name="fk_repository_templates_repository_id_repositories",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["extraction_templates.id"],
            name="fk_repository_templates_template_id_extraction_templates",
        ),
    )
    op.create_table(
        "document_extractions",
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("enqueue_generation", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("recovery_count", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("document_id", name="pk_document_extractions"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_document_extractions_document_id_documents",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["extraction_templates.id"],
            name="fk_document_extractions_template_id_extraction_templates",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'extracting', 'extracted', 'failed')",
            name="ck_document_extractions_status",
        ),
        sa.CheckConstraint(
            "enqueue_generation >= 0", name="ck_document_extractions_enqueue_generation"
        ),
    )
    op.create_index("ix_document_extractions_template_id", "document_extractions", ["template_id"])
    op.create_index(
        "ix_document_extractions_started_at",
        "document_extractions",
        ["started_at"],
        postgresql_where=sa.text("status = 'extracting'"),
    )
    op.create_table(
        "field_values",
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_key", sa.Text(), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_type", sa.Text(), nullable=False),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("value_number", sa.Numeric(), nullable=True),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("manual", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("document_id", "field_key", name="pk_field_values"),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="fk_field_values_document_id_documents"
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["extraction_templates.id"],
            name="fk_field_values_template_id_extraction_templates",
        ),
        sa.CheckConstraint(
            "field_type IN ('text', 'number', 'date', 'choice')",
            name="ck_field_values_field_type",
        ),
        sa.CheckConstraint(
            "num_nonnulls(value_text, value_number, value_date) = 1"
            " AND (value_text IS NOT NULL) = (field_type IN ('text', 'choice'))"
            " AND (value_number IS NOT NULL) = (field_type = 'number')",
            name="ck_field_values_one_value",
        ),
    )
    op.create_index(
        "ix_field_values_text",
        "field_values",
        ["template_id", "field_key", sa.text("lower(value_text)")],
    )
    op.create_index(
        "ix_field_values_number", "field_values", ["template_id", "field_key", "value_number"]
    )
    op.create_index(
        "ix_field_values_date", "field_values", ["template_id", "field_key", "value_date"]
    )

    # Existing outbox rows are processing jobs; the kind becomes part of the key.
    op.add_column(
        "outbox_jobs",
        sa.Column("kind", sa.Text(), nullable=False, server_default="process"),
    )
    op.alter_column("outbox_jobs", "kind", server_default=None)
    op.drop_constraint("pk_outbox_jobs", "outbox_jobs", type_="primary")
    op.create_primary_key(
        "pk_outbox_jobs", "outbox_jobs", ["document_id", "kind", "enqueue_generation"]
    )
    op.create_check_constraint(
        "ck_outbox_jobs_kind", "outbox_jobs", "kind IN ('process', 'extract')"
    )

    # Existing chunks are text chunks.
    op.add_column("chunks", sa.Column("kind", sa.Text(), nullable=False, server_default="text"))
    op.create_check_constraint("ck_chunks_kind", "chunks", "kind IN ('text', 'fields')")
    op.create_check_constraint("ck_chunks_fields_seq", "chunks", "(kind = 'fields') = (seq = -1)")


def downgrade() -> None:
    op.execute("DELETE FROM chunks WHERE kind = 'fields'")
    op.drop_constraint("ck_chunks_fields_seq", "chunks", type_="check")
    op.drop_constraint("ck_chunks_kind", "chunks", type_="check")
    op.drop_column("chunks", "kind")
    op.execute("DELETE FROM outbox_jobs WHERE kind = 'extract'")
    op.drop_constraint("ck_outbox_jobs_kind", "outbox_jobs", type_="check")
    op.drop_constraint("pk_outbox_jobs", "outbox_jobs", type_="primary")
    op.drop_column("outbox_jobs", "kind")
    op.create_primary_key("pk_outbox_jobs", "outbox_jobs", ["document_id", "enqueue_generation"])
    op.drop_index("ix_field_values_date", table_name="field_values")
    op.drop_index("ix_field_values_number", table_name="field_values")
    op.drop_index("ix_field_values_text", table_name="field_values")
    op.drop_table("field_values")
    op.drop_index("ix_document_extractions_started_at", table_name="document_extractions")
    op.drop_index("ix_document_extractions_template_id", table_name="document_extractions")
    op.drop_table("document_extractions")
    op.drop_table("repository_templates")
    op.drop_constraint(
        "fk_repositories_default_template_id_extraction_templates",
        "repositories",
        type_="foreignkey",
    )
    op.drop_column("repositories", "default_template_id")
    op.drop_index("uq_extraction_templates_name_lower_active", table_name="extraction_templates")
    op.drop_table("extraction_templates")
