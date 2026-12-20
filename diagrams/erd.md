# Core data model

This draft ERD covers users and their API keys, repository access, document metadata, processing jobs, the search index, saved contexts, extraction templates and values, and system settings.
The search schema and its query are decided in [ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md); where this diagram and the ADR differ, the ADR applies.

```mermaid
erDiagram
    USER ||--o{ API_KEY : owns
    USER ||--o{ REPOSITORY_MEMBERSHIP : holds
    REPOSITORY ||--o{ REPOSITORY_MEMBERSHIP : grants
    USER ||--o{ DOCUMENT : uploads
    REPOSITORY ||--o{ DOCUMENT : contains
    DOCUMENT ||--o{ OUTBOX_JOB : schedules
    DOCUMENT ||--o{ CHUNK : "is split into"
    USER |o--o{ SYSTEM_SETTING : "last changed"
    USER ||--o{ CONTEXT : owns
    CONTEXT ||--o{ CONTEXT_DOCUMENT : selects
    DOCUMENT ||--o{ CONTEXT_DOCUMENT : "is selected in"
    CONTEXT ||--o{ CONTEXT_PASSAGE : selects
    CHUNK ||--o{ CONTEXT_PASSAGE : "is selected in"
    REPOSITORY |o--o{ EXTRACTION_TEMPLATE : "owns (none: global)"
    REPOSITORY ||--o{ REPOSITORY_TEMPLATE : enables
    EXTRACTION_TEMPLATE ||--o{ REPOSITORY_TEMPLATE : "is enabled in"
    EXTRACTION_TEMPLATE |o--o{ REPOSITORY : "is default of"
    DOCUMENT ||--o| DOCUMENT_EXTRACTION : "is extracted with"
    EXTRACTION_TEMPLATE ||--o{ DOCUMENT_EXTRACTION : "is used by"
    DOCUMENT ||--o{ FIELD_VALUE : has

    USER {
        id id PK
        string username UK
        string password_hash
        boolean active
        boolean is_global_admin
        integer token_version
    }

    API_KEY {
        id id PK "Key ID, part of the idk_ key"
        id user_id FK
        string secret_hash "SHA-256 of the secret"
        timestamp created_at
        timestamp expires_at "Optional"
        timestamp revoked_at "Optional"
    }

    REPOSITORY {
        id id PK
        string name
        boolean active
        id default_template_id FK "Optional"
    }

    REPOSITORY_MEMBERSHIP {
        id repository_id PK, FK
        id user_id PK, FK
        string role
    }

    DOCUMENT {
        id id PK
        id repository_id FK
        id uploader_id FK
        string name
        integer size_bytes
        string sha256
        timestamp uploaded_at
        boolean active
        string processing_status
        integer enqueue_generation
        integer processing_attempt
        integer recovery_count
        timestamp processing_started_at "Optional"
        string processing_step "Optional"
        string error_message "Optional"
    }

    OUTBOX_JOB {
        id document_id PK, FK
        string kind PK "process or extract"
        integer enqueue_generation PK
        timestamp published_at "Optional until confirmed"
    }

    CHUNK {
        id id PK
        id document_id FK
        integer seq "Order within the document, unique per document"
        integer page "PDF page of the passage"
        text text "Page evidence or searchable extracted fields"
        jsonb boxes "Normalized PDF rectangles"
        string content_type "Docling item label"
        text context_text "Retrieval context separate from evidence"
        integer embedding_version "1 legacy, 2 page-aware, 3 with local summary"
        string[] headings "Section headings above the passage"
        string text_search_config "german, english or simple"
        tsvector tsv "Built with text_search_config"
        tsvector tsv_simple "Built with simple, keeps identifiers"
        vector embedding "vector(1024), BAAI/bge-m3 (ADR-0014); empty before reprocessing"
        string embedding_model "Set together with embedding"
        string kind "text, or fields for the extracted values (seq -1)"
    }

    EXTRACTION_TEMPLATE {
        id id PK
        id repository_id FK "Optional; empty for a global template"
        string name
        string description "Optional"
        jsonb fields "key, label, type, choices, instruction"
        integer version
        boolean active
        timestamp created_at
        timestamp updated_at
    }

    REPOSITORY_TEMPLATE {
        id repository_id PK, FK
        id template_id PK, FK "Global template"
    }

    DOCUMENT_EXTRACTION {
        id document_id PK, FK
        id template_id FK
        integer template_version "Optional; of the last extraction"
        string status "pending, extracting, extracted, failed"
        integer enqueue_generation
        integer attempt
        integer recovery_count
        timestamp started_at "Optional"
        string error_message "Optional"
        timestamp extracted_at "Optional"
    }

    FIELD_VALUE {
        id document_id PK, FK
        string field_key PK
        id template_id FK
        string field_type
        string value_text "Optional"
        numeric value_number "Optional"
        date value_date "Optional"
        integer page "Optional"
        boolean manual
        string source_text "Optional"
    }

    CONTEXT {
        id id PK
        id owner_id FK
        string name
        timestamp created_at
        timestamp updated_at
    }

    CONTEXT_DOCUMENT {
        id context_id PK, FK
        id document_id PK, FK
        timestamp added_at
    }

    CONTEXT_PASSAGE {
        id context_id PK, FK
        id chunk_id PK, FK "ON DELETE CASCADE"
        timestamp added_at
    }

    SYSTEM_SETTING {
        string name PK "answer_provider or extraction_provider"
        string value "local or external"
        id updated_by FK "Global Admin; empty for the migration's default"
        timestamp updated_at
    }
```

## Constraints

- IDs are UUIDs generated by the application.
- Usernames are unique case-insensitively, and login compares them the same way; they consist of ASCII letters, digits, `.`, `_` and `-`, so the comparison is identical in the application and the database. Changes that could remove the last active Global Admin must enforce that invariant even when requests run concurrently.
- An API key belongs to one user and is stored only as the SHA-256 hash of its secret; the clear-text key is shown once at creation. A key is accepted only if it is not revoked, not expired and its owner is active ([ADR-0004](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md)).
- System settings are a small key-value table changed only by a Global Admin. Each row stores who changed it last and when; every change is also logged as a security-relevant event. The migrations create `answer_provider` and `extraction_provider` with the value `local` and no `updated_by`; the answer path reads the first on every request and responds 503 without calling any model if it cannot be read ([ADR-0010](../docs/adr/0010-generate-answers-locally-with-opt-in-external-provider.md)), the worker reads the second for every extraction job and fails the extraction without a model call if it cannot be read ([ADR-0021](../docs/adr/0021-allow-the-external-provider-for-extraction-with-a-separate-switch.md)). The external provider's connection and API key are deployment configuration and never stored here.
- Active repository names are unique case-insensitively. A membership gives one user one role in a repository: Repo Admin, Contributor, or Reader. Global Admin access comes from the user record.
- Document activity and processing status are independent. Processing statuses are `pending`, `processing`, `indexed`, and `failed`. The original is stored under a key derived from the document ID. Repeated uploads can share a checksum and each receives its own ID.
- After the original is stored, the upload commits the document and its first outbox job together. When a transaction's commit outcome is unknown, retain the original until the database state can be verified.
- The enqueue generation is defined in [ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md). Upload sets it to 1; each retry or recovery advances it and inserts a new outbox row in the same transaction. Jobs carry document ID and generation; claim and dead-letter updates check the message's generation against the document's current generation. Published outbox rows are deleted after a retention period; unpublished rows are kept until they are published. The separate `processing_attempt` guards writes from workers after a claim.
- A chunk belongs to one document and carries the page of its passage. The worker replaces all chunks of a document and sets it `indexed` in one transaction that locks the document row and checks that it is active and the attempt is current, so reprocessing never duplicates chunks.
- Indexes on `CHUNK`: GIN on `tsv` and on `tsv_simple`, GIN `pg_trgm` on `text`, HNSW (cosine) on `embedding`, and a unique B-tree on `document_id, seq`. Every search sub-query joins `CHUNK → DOCUMENT → REPOSITORY` and filters on the repository scope, active document, status `indexed`, and active repository. The vector sub-query uses only chunks whose `embedding_model` is the configured model.
- `embedding` and `embedding_model` are both set or both empty. Chunks indexed before the embedding model was added (phase 4a) have neither; their documents are found only lexically until they are reprocessed ([ADR-0014](../docs/adr/0014-use-bge-m3-as-embedding-model.md)).
- A context belongs to one user and holds at most 100 documents, each once, from any repositories. It stores only document IDs: whether a selected document is shown or used for an answer is decided on every request from the owner's current roles and the document's and repository's state ([ADR-0017](../docs/adr/0017-answer-questions-about-saved-contexts-through-filtered-search.md)). Deleting a context deletes its rows; documents are never deleted, so `CONTEXT_DOCUMENT` keeps its foreign key to them. A context also holds at most 100 single passages (`CONTEXT_PASSAGE`, text chunks only); a passage's availability is decided by its document, and the row goes away with its chunk when processing replaces the document's chunks (`ON DELETE CASCADE`, index on `chunk_id`; ADR-0017, rule 9).
- Extraction templates are global (no repository) or belong to one repository; names of active templates are unique case-insensitively per repository and among the global ones. A field's key and type never change; every other change increases the version. `REPOSITORY_TEMPLATE` lists the global templates a repository has enabled; a repository's default template is one of its own active templates or an enabled active global one ([ADR-0019](../docs/adr/0019-extract-template-fields-with-the-local-model-after-indexing.md)).
- A document has a `DOCUMENT_EXTRACTION` row exactly when it has a template. Its enqueue generation and attempt work like the document's for processing, for outbox rows of kind `extract`. Each `FIELD_VALUE` row holds exactly one typed value; a successful extraction replaces the rows that are not `manual`. B-tree indexes on `(template_id, field_key, value_text)`, `(template_id, field_key, value_number)` and `(template_id, field_key, value_date)` serve field conditions, order and facets.
- A document has at most one chunk of kind `fields`, with `seq` −1; processing replaces only the chunks of kind `text`. Answers and the passage map use only chunks of kind `text`.

See the [requirements](../docs/requirements.md), [authentication ADR](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md), and [upload ADR](../docs/adr/0012-validate-uploads-before-storing-original-and-metadata.md).
