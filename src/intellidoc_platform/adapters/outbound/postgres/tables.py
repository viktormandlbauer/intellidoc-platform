"""Table definitions used by the repositories and as the Alembic target metadata.

The schema itself is created only by the migrations in ``migrations/versions``.
"""

from pgvector.sqlalchemy import VECTOR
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
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, UUID

from intellidoc_platform.domain.documents import EMBEDDING_DIMENSIONS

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

# Documents being processed, for the recovery sweep (ADR-0007).
Index(
    "ix_documents_processing_started_at",
    documents.c.processing_started_at,
    postgresql_where=documents.c.processing_status == "processing",
)

outbox_jobs = Table(
    "outbox_jobs",
    metadata,
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    Column("enqueue_generation", Integer, primary_key=True),
    Column("published_at", DateTime(timezone=True), nullable=True),
)
# Unpublished jobs for the relay, published ones for the retention cleanup (ADR-0007).
Index(
    "ix_outbox_jobs_unpublished",
    outbox_jobs.c.enqueue_generation,
    outbox_jobs.c.document_id,
    postgresql_where=outbox_jobs.c.published_at.is_(None),
)
Index(
    "ix_outbox_jobs_published_at",
    outbox_jobs.c.published_at,
    postgresql_where=outbox_jobs.c.published_at.is_not(None),
)

TEXT_SEARCH_CONFIGS = ("german", "english", "simple")

# The search index (ADR-0009). The embedding vector and its model identifier are added by a
# later migration together with the embedding model (C-2); the vector dimension depends on it.
chunks = Table(
    "chunks",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("page", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("headings", ARRAY(Text), nullable=False),
    Column("text_search_config", Text, nullable=False),
    Column("tsv", TSVECTOR, nullable=False),
    Column("tsv_simple", TSVECTOR, nullable=False),
    # Empty for chunks indexed before the embedding model existed (ADR-0009, ADR-0014).
    Column("embedding", VECTOR(EMBEDDING_DIMENSIONS)),
    Column("embedding_model", Text),
    # Also the B-tree on document_id of diagrams/erd.md.
    UniqueConstraint("document_id", "seq"),
    CheckConstraint("page >= 1", name="page"),
    CheckConstraint("(embedding IS NULL) = (embedding_model IS NULL)", name="embedding_model"),
    CheckConstraint(f"text_search_config IN {TEXT_SEARCH_CONFIGS!r}", name="text_search_config"),
)
Index("ix_chunks_tsv", chunks.c.tsv, postgresql_using="gin")
Index("ix_chunks_tsv_simple", chunks.c.tsv_simple, postgresql_using="gin")
Index(
    "ix_chunks_text_trgm",
    chunks.c.text,
    postgresql_using="gin",
    postgresql_ops={"text": "gin_trgm_ops"},
)
Index(
    "ix_chunks_embedding",
    chunks.c.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)

# Saved contexts: a user's selection of documents, by ID only (diagrams/erd.md, ADR-0017).
contexts = Table(
    "contexts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("owner_id", UUID(as_uuid=True), ForeignKey("users.id"), nullable=False),
    Column("name", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name"),
)
# The owner's contexts, most recently changed first (REQ-CTX-1).
Index("ix_contexts_owner_id_updated_at", contexts.c.owner_id, contexts.c.updated_at)

context_documents = Table(
    "context_documents",
    metadata,
    Column("context_id", UUID(as_uuid=True), ForeignKey("contexts.id"), primary_key=True),
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    Column("added_at", DateTime(timezone=True), nullable=False),
)

ANSWER_PROVIDERS = ("local", "external")

# System-wide settings (diagrams/erd.md, ADR-0010). The migration creates answer_provider = local.
system_settings = Table(
    "system_settings",
    metadata,
    Column("name", Text, primary_key=True),
    Column("value", Text, nullable=False),
    # The Global Admin who changed it last; empty for the migration's default.
    Column("updated_by", UUID(as_uuid=True), ForeignKey("users.id"), nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        f"name <> 'answer_provider' OR value IN {ANSWER_PROVIDERS!r}", name="answer_provider"
    ),
)
