"""Table definitions used by the repositories and as the Alembic target metadata.

The schema itself is created only by the migrations in ``migrations/versions``.
"""

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID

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
    # One of the repository's available templates (ADR-0019); the foreign key is added with the
    # templates table, which references repositories itself.
    Column(
        "default_template_id",
        UUID(as_uuid=True),
        ForeignKey("extraction_templates.id", use_alter=True),
        nullable=True,
    ),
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

JOB_KINDS = ("process", "extract")

outbox_jobs = Table(
    "outbox_jobs",
    metadata,
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    # Processing or field extraction (ADR-0019); the generation is the document's or the
    # extraction's.
    Column("kind", Text, primary_key=True),
    Column("enqueue_generation", Integer, primary_key=True),
    Column("published_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(f"kind IN {JOB_KINDS!r}", name="kind"),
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
CHUNK_KINDS = ("text", "fields")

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
    Column("boxes", JSONB, nullable=False, server_default="[]"),
    Column("content_type", Text, nullable=False, server_default="text"),
    Column("context_text", Text, nullable=False, server_default=""),
    Column("embedding_version", Integer, nullable=False, server_default="1"),
    Column("text_search_config", Text, nullable=False),
    Column("tsv", TSVECTOR, nullable=False),
    Column("tsv_simple", TSVECTOR, nullable=False),
    # Empty for chunks indexed before the embedding model existed (ADR-0009, ADR-0014).
    Column("embedding", VECTOR(EMBEDDING_DIMENSIONS)),
    Column("embedding_model", Text),
    # Text from processing, or the extracted values of the document (ADR-0019, rule 7).
    Column("kind", Text, nullable=False, server_default="text"),
    # Also the B-tree on document_id of diagrams/erd.md.
    UniqueConstraint("document_id", "seq"),
    CheckConstraint("page >= 1", name="page"),
    CheckConstraint(f"kind IN {CHUNK_KINDS!r}", name="kind"),
    CheckConstraint("(kind = 'fields') = (seq = -1)", name="fields_seq"),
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

# Single passages of a context (REQ-CTX-5). A passage goes away with its chunk when the document's
# chunks are replaced, so the chunk can be deleted without touching contexts (ADR-0017, rule 9).
context_passages = Table(
    "context_passages",
    metadata,
    Column("context_id", UUID(as_uuid=True), ForeignKey("contexts.id"), primary_key=True),
    Column(
        "chunk_id",
        UUID(as_uuid=True),
        ForeignKey("chunks.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("added_at", DateTime(timezone=True), nullable=False),
)
# Deleting chunks looks up the passages that select them.
Index("ix_context_passages_chunk_id", context_passages.c.chunk_id)

MODEL_PROVIDERS = ("local", "external")

# System-wide settings (diagrams/erd.md, ADR-0010, ADR-0021). The migrations create
# answer_provider = local and extraction_provider = local.
system_settings = Table(
    "system_settings",
    metadata,
    Column("name", Text, primary_key=True),
    Column("value", Text, nullable=False),
    # The Global Admin who changed it last; empty for the migration's default.
    Column("updated_by", UUID(as_uuid=True), ForeignKey("users.id"), nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        f"name <> 'answer_provider' OR value IN {MODEL_PROVIDERS!r}", name="answer_provider"
    ),
    CheckConstraint(
        f"name <> 'extraction_provider' OR value IN {MODEL_PROVIDERS!r}",
        name="extraction_provider",
    ),
)

FIELD_TYPES = ("text", "number", "date", "choice")
EXTRACTION_STATUSES = ("pending", "extracting", "extracted", "failed")
TEMPLATE_NAME_UNIQUE_INDEX = "uq_extraction_templates_name_lower_active"

# Extraction templates (diagrams/erd.md, ADR-0019); repository_id is empty for global ones.
extraction_templates = Table(
    "extraction_templates",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("repository_id", UUID(as_uuid=True), ForeignKey("repositories.id"), nullable=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=True),
    # Validated by the domain: [{key, label, type, choices, instruction}].
    Column("fields", JSONB, nullable=False),
    Column("version", Integer, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("version >= 1", name="version"),
)
# Names of active templates are unique per repository and among the global ones (REQ-EXT-1);
# the nil UUID stands for "global", because NULLs are distinct in a unique index.
Index(
    TEMPLATE_NAME_UNIQUE_INDEX,
    func.coalesce(
        extraction_templates.c.repository_id,
        text("'00000000-0000-0000-0000-000000000000'::uuid"),
    ),
    func.lower(extraction_templates.c.name),
    unique=True,
    postgresql_where=extraction_templates.c.active,
)

# The global templates a repository has enabled (REQ-EXT-3).
repository_templates = Table(
    "repository_templates",
    metadata,
    Column("repository_id", UUID(as_uuid=True), ForeignKey("repositories.id"), primary_key=True),
    Column(
        "template_id",
        UUID(as_uuid=True),
        ForeignKey("extraction_templates.id"),
        primary_key=True,
    ),
)

document_extractions = Table(
    "document_extractions",
    metadata,
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    Column(
        "template_id",
        UUID(as_uuid=True),
        ForeignKey("extraction_templates.id"),
        nullable=False,
        index=True,
    ),
    Column("template_version", Integer, nullable=True),
    Column("status", Text, nullable=False),
    Column("enqueue_generation", Integer, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("recovery_count", Integer, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("error_message", Text, nullable=True),
    Column("extracted_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(f"status IN {EXTRACTION_STATUSES!r}", name="status"),
    CheckConstraint("enqueue_generation >= 0", name="enqueue_generation"),
)
# Extractions in progress, for the recovery sweep.
Index(
    "ix_document_extractions_started_at",
    document_extractions.c.started_at,
    postgresql_where=document_extractions.c.status == "extracting",
)

field_values = Table(
    "field_values",
    metadata,
    Column("document_id", UUID(as_uuid=True), ForeignKey("documents.id"), primary_key=True),
    Column("field_key", Text, primary_key=True),
    Column(
        "template_id", UUID(as_uuid=True), ForeignKey("extraction_templates.id"), nullable=False
    ),
    Column("field_type", Text, nullable=False),
    Column("value_text", Text, nullable=True),
    Column("value_number", Numeric, nullable=True),
    Column("value_date", Date, nullable=True),
    Column("page", Integer, nullable=True),
    Column("manual", Boolean, nullable=False),
    # The value as written in the document, for highlighting (ADR-0019, rule 5).
    Column("source_text", Text, nullable=True),
    CheckConstraint(f"field_type IN {FIELD_TYPES!r}", name="field_type"),
    CheckConstraint(
        "num_nonnulls(value_text, value_number, value_date) = 1"
        " AND (value_text IS NOT NULL) = (field_type IN ('text', 'choice'))"
        " AND (value_number IS NOT NULL) = (field_type = 'number')",
        name="one_value",
    ),
)
# Field conditions, order and facets (REQ-SRCH-10..12).
Index(
    "ix_field_values_text",
    field_values.c.template_id,
    field_values.c.field_key,
    func.lower(field_values.c.value_text),
)
Index(
    "ix_field_values_number",
    field_values.c.template_id,
    field_values.c.field_key,
    field_values.c.value_number,
)
Index(
    "ix_field_values_date",
    field_values.c.template_id,
    field_values.c.field_key,
    field_values.c.value_date,
)
