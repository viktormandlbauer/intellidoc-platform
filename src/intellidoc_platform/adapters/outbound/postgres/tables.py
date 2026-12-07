"""Table definitions used by the repositories and as the Alembic target metadata.

The schema itself is created only by the migrations in ``migrations/versions``.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

USERNAME_UNIQUE_INDEX = "uq_users_username_lower"

users = Table(
    "users",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("username", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("is_global_admin", Boolean, nullable=False),
    Column("token_version", Integer, nullable=False),
)
# Usernames are unique case-insensitively (diagrams/erd.md).
Index(USERNAME_UNIQUE_INDEX, func.lower(users.c.username), unique=True)

REPOSITORY_NAME_UNIQUE_INDEX = "uq_repositories_name_lower_active"

repositories = Table(
    "repositories",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False),
    Column("active", Boolean, nullable=False),
)
# Names of active repositories are unique case-insensitively (REQ-REP-1).
Index(
    REPOSITORY_NAME_UNIQUE_INDEX,
    func.lower(repositories.c.name),
    unique=True,
    postgresql_where=repositories.c.active,
)

ROLES = ("repo_admin", "contributor", "reader")

repository_memberships = Table(
    "repository_memberships",
    metadata,
    Column(
        "repository_id",
        UUID(as_uuid=True),
        ForeignKey("repositories.id"),
        primary_key=True,
    ),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True, index=True),
    Column("role", Text, nullable=False),
    CheckConstraint(f"role IN {ROLES!r}", name="role"),
)

PROCESSING_STATUSES = ("pending", "processing", "indexed", "failed")

documents = Table(
    "documents",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("repository_id", UUID(as_uuid=True), ForeignKey("repositories.id"), nullable=False),
    Column("uploader_id", UUID(as_uuid=True), ForeignKey("users.id"), nullable=False),
    Column("name", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("active", Boolean, nullable=False),
    Column("processing_status", Text, nullable=False),
    Column("enqueue_generation", Integer, nullable=False),
    Column("processing_attempt", Integer, nullable=False),
    Column("recovery_count", Integer, nullable=False),
    Column("processing_started_at", DateTime(timezone=True), nullable=True),
    Column("processing_step", Text, nullable=True),
    Column("error_message", Text, nullable=True),
    CheckConstraint(f"processing_status IN {PROCESSING_STATUSES!r}", name="processing_status"),
    CheckConstraint("size_bytes >= 0", name="size_bytes"),
    CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256"),
    CheckConstraint("enqueue_generation >= 1", name="enqueue_generation"),
)
# Listing of a repository's active documents, newest first (REQ-DOC-4).
Index(
    "ix_documents_repository_id_uploaded_at",
    documents.c.repository_id,
    documents.c.uploaded_at,
    postgresql_where=documents.c.active,
)

outbox_jobs = Table(
    "outbox_jobs",
    metadata,
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    Column("enqueue_generation", Integer, primary_key=True),
    Column("published_at", DateTime(timezone=True), nullable=True),
)
