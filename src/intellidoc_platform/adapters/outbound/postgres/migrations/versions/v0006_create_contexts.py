"""Create the saved contexts and their selected documents (diagrams/erd.md, ADR-0017).

Tables CONTEXT and CONTEXT_DOCUMENT. A context stores document IDs only; access is decided on
every request from the owner's repository roles.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contexts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_contexts"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name="fk_contexts_owner_id_users"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="ck_contexts_name"),
    )
    op.create_index("ix_contexts_owner_id_updated_at", "contexts", ["owner_id", "updated_at"])
    op.create_table(
        "context_documents",
        sa.Column("context_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("context_id", "document_id", name="pk_context_documents"),
        sa.ForeignKeyConstraint(
            ["context_id"], ["contexts.id"], name="fk_context_documents_context_id_contexts"
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name="fk_context_documents_document_id_documents"
        ),
    )


def downgrade() -> None:
    op.drop_table("context_documents")
    op.drop_index("ix_contexts_owner_id_updated_at", table_name="contexts")
    op.drop_table("contexts")
