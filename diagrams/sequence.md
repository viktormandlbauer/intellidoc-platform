# Sequence diagrams

These diagrams show the runtime order of the main MVP flows across the containers of the [architecture overview](../docs/architecture.md#3-level-2--containers).
They illustrate the decisions in the [ADRs](../docs/adr/README.md) and add no rules of their own; where a diagram and an ADR differ, the ADR applies.

Conventions:

- The reverse proxy is left out; every client request passes through it.
- Every error response uses the JSON error format (NFR-8).
- "Fenced" means the write is conditional on status `processing` and on `processing_attempt` still being the claimed number ([ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md)).

## 1. Sign in

[ADR-0004](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md), REQ-AUT-1.

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant API
    participant PG as PostgreSQL

    C->>API: Log in (username, password)
    API->>PG: Load user by username
    PG-->>API: password_hash, active, token_version (or no row)
    API->>API: Verify password (Argon2id) against the stored hash,<br/>or against a dummy hash if the user is unknown
    alt unknown user, wrong password or inactive user
        API-->>C: 401, same response in every case
    else valid
        API->>API: Sign JWT (sub, iat, exp, ver = token_version)
        API-->>C: 200, access token
    end
```

## 2. Authenticated request

Every request except login and health check starts like this ([ADR-0004](../docs/adr/0004-authenticate-with-signed-jwt-and-per-request-user-check.md), REQ-AUT-2, REQ-USR-4).
The later diagrams show it as "Authenticate".

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant API
    participant PG as PostgreSQL

    C->>API: Request with bearer token or API key
    alt bearer token
        API->>API: Verify HS256 signature and exp
    else API key (idk_…)
        API->>PG: Load key by key ID
        PG-->>API: Secret hash, owner, expiry, revocation time
        API->>API: Compare SHA-256 of secret (constant time), check expiry and revocation
    end
    API->>PG: Load user by primary key
    PG-->>API: active, token_version, is_global_admin
    alt credential invalid, user missing or inactive, or token ver outdated
        API-->>C: 401
    else valid
        API->>API: Build Principal
        Note over API: The use case runs with this Principal
    end
```

## 3. Upload

[ADR-0012](../docs/adr/0012-validate-uploads-before-storing-original-and-metadata.md), US-5.
Publishing the job happens later, in the [outbox relay](#4-outbox-relay).

```mermaid
sequenceDiagram
    autonumber
    actor C as Contributor
    participant API
    participant T as Temporary file
    participant S3 as RustFS
    participant PG as PostgreSQL

    C->>API: Upload PDF to repository (multipart)
    Note over API,PG: Authenticate
    API->>PG: Load the Principal's role in the repository
    alt no role, or repository inactive
        API-->>C: 404
    else Reader
        API-->>C: 403
    else declared Content-Length above limit
        API-->>C: 413, nothing read
    else Contributor or higher
        loop each part of the streamed file
            API->>T: Write bytes, count size, update SHA-256
            break size above limit
                API->>T: Delete
                API-->>C: 413
            end
        end
        API->>T: Check PDF header, open without password, at least one page
        alt not a valid PDF
            API->>T: Delete
            API-->>C: 415
        else valid
            API->>API: Generate document ID
            API->>S3: Put original under key from document ID
            API->>PG: One transaction: document row (pending, name, size, checksum, uploader, timestamp,<br/>enqueue_generation 1) and outbox row (generation 1),<br/>own transaction ID read before COMMIT
            alt rolled back
                API->>S3: Delete object (as far as possible)
                API->>T: Delete
                API-->>C: 5xx
            else commit outcome unknown (connection lost while committing)
                API->>PG: New connection: pg_xact_status(transaction ID)
                alt committed
                    API->>T: Delete
                    API-->>C: 201, document ID, status pending, metadata
                else aborted
                    API->>S3: Delete object (as far as possible)
                    API->>T: Delete
                    API-->>C: 5xx
                else in progress, or check fails
                    Note over API,S3: Object kept: the transaction may still commit
                    API->>T: Delete
                    API-->>C: 503
                end
            else committed
                API->>T: Delete
                API-->>C: 201, document ID, status pending, metadata
            end
        end
    end
```

## 4. Outbox relay

Runs in every API instance ([ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md)).
Outbox rows are written by upload, by retry (`failed → pending`) and by the recovery sweep.

```mermaid
sequenceDiagram
    autonumber
    participant R as Outbox relay (API)
    participant PG as PostgreSQL
    participant MQ as RabbitMQ

    loop every polling interval
        R->>PG: Claim unpublished outbox rows (FOR UPDATE SKIP LOCKED)
        PG-->>R: Rows (document_id, enqueue_generation)
        loop each row
            R->>MQ: Publish Job(document_id, enqueue_generation) to document.process, persistent
            MQ-->>R: Publisher confirm
            R->>PG: Set published_at
        end
        R->>PG: Commit
    end
    loop every cleanup interval
        R->>PG: Delete a batch of rows published before the retention period (SKIP LOCKED)
    end
    Note over R,MQ: A crash between publish and commit causes a duplicate message,<br/>which the worker's conditional claim drops
```

## 5. Processing a document

[ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md), [ADR-0008](../docs/adr/0008-process-documents-with-docling-in-isolated-child-process.md), [ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md), REQ-ING-1 to REQ-ING-4.

```mermaid
sequenceDiagram
    autonumber
    participant MQ as RabbitMQ
    box Processing worker
        participant W as Consumer and pipeline runner
        participant X as Docling child process
    end
    participant S3 as RustFS
    participant E as Embedding service
    participant PG as PostgreSQL

    MQ->>W: Job(document_id, enqueue_generation), prefetch 1
    W->>PG: Claim if pending, generation current, document and repository active:<br/>processing, attempt + 1, started_at, step extract
    alt no row updated (claimed elsewhere, finished, inactive or older generation)
        W->>MQ: Ack, drop
    else claimed with attempt n
        W->>S3: Read original
        S3-->>W: PDF, written to a temporary file
        W->>X: Convert the file, wait until the deadline (started_at + timeout)
        X->>X: Text layer, OCR per page, layout
        X-->>W: Progress: conversion done
        W->>PG: Fenced: step chunk
        X->>X: Chunks with page and headings
        alt deadline passed or memory limit exceeded
            W->>X: Kill, start a new child
            W->>PG: Fenced: failed, current step (extract or chunk), "timeout" or "memory limit"
            W->>MQ: Ack
        else error in the child
            X-->>W: Exception, or exit without result
            W->>PG: Fenced: failed, current step, error message
            W->>MQ: Ack
        else chunks returned
            X-->>W: Chunks (text, page, headings)
            W->>W: Detect document language
            W->>PG: Fenced: step embed
            W->>E: Embed passages (remaining time as timeout)
            E-->>W: Vectors
            W->>PG: Fenced: step index
            W->>PG: One transaction: lock document, check active and attempt n,<br/>delete old text chunks, insert new chunks, set indexed,<br/>with a template: extraction pending, generation + 1, outbox row (extract)
            W->>MQ: Ack
        end
    end
    Note over W,PG: At each step boundary: document inactive → write nothing, ack, status unchanged.<br/>Error or timeout in embed or index → fenced failed with that step, ack.
```

## 6. Recovery and undeliverable jobs

[ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md), NFR-7.
The recovery sweep resets documents whose worker stopped during processing; the dead-letter consumer fails documents whose job could never be claimed.

```mermaid
sequenceDiagram
    autonumber
    box Processing worker
        participant S as Recovery sweep
        participant D as Dead-letter consumer
    end
    participant PG as PostgreSQL
    participant MQ as RabbitMQ

    loop at worker startup and every sweep interval
        S->>PG: Find active documents in processing whose lease expired<br/>(started_at + timeout + margin)
        loop each document, conditional update in one transaction
            alt maximum number of recoveries not reached
                S->>PG: pending, recovery_count + 1, enqueue_generation + 1, new outbox row
            else maximum reached
                S->>PG: failed, recorded step, "processing interrupted repeatedly"
            end
        end
    end

    MQ->>D: Job dead-lettered after the delivery limit
    D->>PG: failed, step deliver, only if still pending, generation current,<br/>document and repository active
    D->>MQ: Ack
```

## 7. Search

[ADR-0005](../docs/adr/0005-filter-search-by-repository-at-query-time.md), [ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md), US-7, US-8.

```mermaid
sequenceDiagram
    autonumber
    actor R as Reader
    participant API
    participant E as Embedding service
    participant PG as PostgreSQL

    R->>API: POST /search (query 1–500 chars, optional repository IDs, offset, limit)
    Note over API,PG: Authenticate
    API->>PG: IDs of active repositories with a role (Global Admin: all active), no cache
    alt lookup fails
        API-->>R: 503, index not queried
    else a requested repository is not accessible
        API-->>R: 404
    else scope empty
        API-->>R: 200, no hits
    else scope = accessible ∩ requested
        API->>E: Embed query (short timeout)
        alt query vector returned
            E-->>API: Query vector
            API->>PG: One hybrid statement, scope and active/indexed filter in every sub-query
            Note right of PG: Language full-text, exact terms,<br/>vectors above minimum similarity<br/>→ RRF → one hit per document
        else embedding service fails or times out
            API->>PG: Same statement without the vector sub-query
        end
        PG-->>API: Page of hits (page number, best passage), total count
        API->>API: Excerpt around the query in each hit's best passage
        API-->>R: 200, hits and total count (semantic: false without vector)
    end
```

## 8. Generated answer

[ADR-0010](../docs/adr/0010-generate-answers-locally-with-opt-in-external-provider.md), US-13, REQ-ANS-5.
Retrieval uses the same scope and statement as [search](#7-search), including the lexical fallback without a query vector (then only exact-term matches are relevant).
The scope alternatives are the same as in search and left out here, except that an empty scope returns "no answer available" (AC-13.5).

```mermaid
sequenceDiagram
    autonumber
    actor R as Reader
    participant API
    participant E as Embedding service
    participant PG as PostgreSQL
    participant M as Answer model (local or external)

    R->>API: Ask (question 1–500 chars, optional repository IDs)
    Note over API,PG: Authenticate, read repository scope as in search
    API->>E: Embed question
    E-->>API: Query vector
    API->>PG: Top-k passages, same statement and scope, not collapsed per document
    PG-->>API: Passages with text, page, exact-term match, cosine similarity
    API->>API: Keep relevant passages: exact-term match or similarity ≥ answer threshold
    alt no relevant passage
        API-->>R: 200, no answer available, model not called
    else relevant passages
        API->>PG: Read answer_provider setting, no cache
        alt setting unreadable, or external without a configured connection
            API-->>R: 503, no model called
        else local or external
            PG-->>API: local or external
            API->>API: Build prompt: passages [1]…[k] within token budget, answer only from them and cite [n]
            alt local
                API->>M: Chat completion (local answer model service)
            else external
                API->>M: Chat completion (external provider, question and passages only)
            end
            alt timeout, concurrency limit or model unavailable
                API-->>R: 503
            else answer text
                M-->>API: Answer with [n] markers
                API->>API: Map [n] to document, repository and page, drop unknown markers
                API-->>R: 200, answer and sources (cited ones marked)
            end
        end
    end
```

## 9. Download

[ADR-0011](../docs/adr/0011-store-originals-in-rustfs.md), [ADR-0002](../docs/adr/0002-use-python-and-fastapi-with-ports-and-adapters.md), US-6, REQ-DOC-5.
Any status can be downloaded; only activity and the role decide.

```mermaid
sequenceDiagram
    autonumber
    actor R as Reader
    participant API
    participant PG as PostgreSQL
    participant S3 as RustFS

    R->>API: Download document (document ID)
    Note over API,PG: Authenticate
    API->>PG: Load document with its repository and the Principal's role there
    alt document missing or inactive, repository inactive, or no role (Global Admin: always a role)
        API-->>R: 404
    else Reader or higher
        API->>S3: Get object under key from document ID, streamed
        S3-->>API: PDF bytes
        API-->>R: 200, application/pdf with the stored name, streamed without holding the file in memory
    end
```

## 10. Deactivate a document

[ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md), [ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md), US-9, REQ-DOC-6, REQ-DOC-7.

```mermaid
sequenceDiagram
    autonumber
    actor C as Contributor
    participant API
    participant PG as PostgreSQL

    C->>API: Deactivate document (document ID)
    Note over API,PG: Authenticate
    API->>PG: Load document with its repository and the Principal's role there
    alt document missing or inactive, repository inactive, or no role (Global Admin: always a role)
        API-->>C: 404
    else Reader, or Contributor who is not the uploader
        API-->>C: 403
    else Contributor who uploaded it, Repo Admin or Global Admin
        API->>PG: Set inactive if still active (waits for the row lock of a running indexing transaction)
        alt no row updated (deactivated concurrently)
            API-->>C: 404
        else updated
            API-->>C: 204
        end
    end
    Note over API,PG: Original and metadata stay in storage (AC-9.4).<br/>The next listing, download and search exclude the document.<br/>A worker processing it writes nothing at its next step boundary or in the indexing transaction.
```

## 11. Extracting template fields

[ADR-0019](../docs/adr/0019-extract-template-fields-with-the-local-model-after-indexing.md), REQ-EXT-6, REQ-EXT-9.
The extraction job is delivered by the outbox relay of §4 like a processing job, with kind `extract`.
Here "fenced" means conditional on extraction status `extracting` and the claimed extraction attempt.

```mermaid
sequenceDiagram
    autonumber
    participant MQ as RabbitMQ
    participant W as Worker: field extractor
    participant M as Local answer model
    participant E as Embedding service
    participant PG as PostgreSQL

    MQ->>W: Job(extract, document_id, enqueue_generation), prefetch 1
    W->>PG: Claim if extraction pending, generation current,<br/>document indexed and active, repository active:<br/>extracting, attempt + 1, started_at
    alt no row updated
        W->>MQ: Ack, drop
    else claimed with attempt n
        W->>PG: Read template and the document's text chunks in order
        W->>W: Prompt: fields with labels, types, instructions;<br/>chunks with page markers up to the character budget
        W->>M: Chat completion, response_format = JSON schema of the template<br/>(remaining time as timeout)
        alt timeout, error or unparsable response
            W->>PG: Fenced: failed, error message
            W->>MQ: Ack
        else values returned
            M-->>W: {key: {value, page}}
            W->>W: Convert each value to its field type,<br/>empty if it does not fit, page only if sent
            W->>E: Embed fields chunk ("label: value" lines)
            E-->>W: Vector, or none if unavailable
            W->>PG: One transaction: lock extraction row, check attempt n and document active,<br/>replace values that are not manual, replace fields chunk,<br/>extracted, template version
            W->>MQ: Ack
        end
    end
    Note over W,PG: Expired lease → recovery sweep requeues with the next generation or fails after repeated interruptions.<br/>Dead-lettered job of the current generation → failed with "the job could not be delivered".
```
