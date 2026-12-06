# Core data model

This draft ERD covers users and their API keys, repository access, document metadata, processing jobs, the search index, and system settings.
The search schema and its query are decided in [ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md); where this diagram and the ADR differ, the ADR applies.

```mermaid
erDiagram
    USER ||--o{ API_KEY : owns
    USER ||--o{ REPOSITORY_MEMBERSHIP : holds
    REPOSITORY ||--o{ REPOSITORY_MEMBERSHIP : grants
    USER ||--o{ DOCUMENT : uploads
    REPOSITORY ||--o{ DOCUMENT : contains
    DOCUMENT ||--|{ OUTBOX_JOB : schedules
    DOCUMENT ||--o{ CHUNK : "is split into"
    USER |o--o{ SYSTEM_SETTING : "last changed"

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
        integer enqueue_generation PK
        timestamp published_at "Optional until confirmed"
    }

    CHUNK {
        id id PK
        id document_id FK
        integer page
        text text
        string text_search_config "german, english or simple"
        tsvector tsv "Built with text_search_config"
        tsvector tsv_simple "Built with simple, keeps identifiers"
        vector embedding "vector(n), n fixed by C-2"
        string embedding_model
    }

    SYSTEM_SETTING {
        string name PK "answer_provider"
        string value "local or external"
        id updated_by FK "Global Admin; empty for the migration's default"
        timestamp updated_at
    }
```

## Constraints

- Usernames are unique under the chosen login comparison rule. Changes that could remove the last active Global Admin must enforce that invariant even when requests run concurrently.
- An API key belongs to one user and is stored only as the SHA-256 hash of its secret; the clear-text key is shown once at creation. A key is accepted only if it is not revoked, not expired and its owner is active ([ADR-0004](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md)).
- System settings are a small key-value table changed only by a Global Admin. Each row stores who changed it last and when; every change is also logged as a security-relevant event. The migration creates `answer_provider` with the value `local` and no `updated_by`; the answer path reads it on every request and responds 503 without calling any model if it cannot be read ([ADR-0010](../docs/adr/0010-generate-answers-locally-with-opt-in-external-provider.md)). The external provider's connection and API key are deployment configuration and never stored here.
- Active repository names are unique case-insensitively. A membership gives one user one role in a repository: Repo Admin, Contributor, or Reader. Global Admin access comes from the user record.
- Document activity and processing status are independent. Processing statuses are `pending`, `processing`, `indexed`, and `failed`. The original is stored under a key derived from the document ID. Repeated uploads can share a checksum and each receives its own ID.
- After the original is stored, the upload commits the document and its first outbox job together. When a transaction's commit outcome is unknown, retain the original until the database state can be verified.
- The enqueue generation is defined in [ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md). Upload sets it to 1; each retry or recovery advances it and inserts a new outbox row in the same transaction. Jobs carry document ID and generation; claim and dead-letter updates check the message's generation against the document's current generation. Published outbox rows are deleted after a retention period; unpublished rows are kept until they are published. The separate `processing_attempt` guards writes from workers after a claim.
- A chunk belongs to one document and carries the page of its passage. The worker replaces all chunks of a document and sets it `indexed` in one transaction that locks the document row and checks that it is active and the attempt is current, so reprocessing never duplicates chunks.
- Indexes on `CHUNK`: GIN on `tsv` and on `tsv_simple`, GIN `pg_trgm` on `text`, HNSW (cosine) on `embedding`, and B-tree on `document_id`. Every search sub-query joins `CHUNK → DOCUMENT → REPOSITORY` and filters on the repository scope, active document, status `indexed`, and active repository. The vector sub-query uses only chunks whose `embedding_model` is the configured model.

See the [requirements](../docs/requirements.md), [authentication ADR](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md), and [upload ADR](../docs/adr/0012-validate-uploads-before-storing-original-and-metadata.md).
