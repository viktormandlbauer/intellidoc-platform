"""Keep PDF evidence locations and retrieval context separate from passage text."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chunks", sa.Column("boxes", JSONB, nullable=False, server_default="[]"))
    op.add_column(
        "chunks", sa.Column("content_type", sa.Text(), nullable=False, server_default="text")
    )
    op.add_column("chunks", sa.Column("context_text", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        "chunks", sa.Column("embedding_version", sa.Integer(), nullable=False, server_default="1")
    )


def downgrade() -> None:
    for name in ("embedding_version", "context_text", "content_type", "boxes"):
        op.drop_column("chunks", name)
