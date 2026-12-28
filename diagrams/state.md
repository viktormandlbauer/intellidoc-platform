# Document processing status

This diagram shows the lifecycle of a document's processing status, which REQ-ING-2 defines and [ADR-0007](../docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md) implements.
It collects the transitions that the [sequence diagrams](sequence.md) show one flow at a time, and adds no rules of its own; where this diagram and an ADR differ, the ADR applies.

Conventions:

- Labels read `trigger [guard] / effect`.
- "Current generation" means the message's `enqueue_generation` equals the document's.
- "Fenced" means the write is conditional on status `processing` and on `processing_attempt` still being the claimed number.
- "Active" means the document and its repository are active.

```mermaid
stateDiagram-v2
    [*] --> pending : Upload / generation 1, outbox row
    pending --> processing : Worker claim [current generation, active] / attempt + 1, started_at
    pending --> failed : Dead-letter consumer [current generation, active] / step deliver

    state processing {
        [*] --> extract
        extract --> chunk
        chunk --> embed
        embed --> index
    }

    processing --> indexed : Indexing transaction [active, attempt current] / replace chunks
    processing --> failed : Fenced write / error, timeout or memory limit, with step
    processing --> pending : Recovery sweep [lease expired, below max recoveries] / generation + 1, recovery_count + 1, outbox row
    processing --> failed : Recovery sweep [lease expired, max recoveries reached] / interrupted repeatedly
    failed --> pending : Retry by Repo Admin or Global Admin / generation + 1, recovery_count 0, outbox row
```

## Transitions

| From | To | Trigger | Guard | Effect in the same transaction | Source |
| --- | --- | --- | --- | --- | --- |
| – | `pending` | Upload | Original stored | Document row with `enqueue_generation` 1, outbox row | [ADR-0012](../docs/adr/0012-validate-uploads-before-storing-original-and-metadata.md), [sequence 3](sequence.md#3-upload) |
| `pending` | `processing` | Worker claims the job | Status `pending`, current generation, active | `processing_attempt` + 1, `processing_started_at`, step `extract` | [sequence 5](sequence.md#5-processing-a-document) |
| `pending` | `failed` | Job dead-lettered after the delivery limit | Still `pending`, current generation, active | Step `deliver` | [sequence 6](sequence.md#6-recovery-and-undeliverable-jobs) |
| `processing` | `indexed` | Indexing transaction | Document row locked, active, attempt current | Old chunks deleted, new chunks inserted | [ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md), [sequence 5](sequence.md#5-processing-a-document) |
| `processing` | `failed` | Error, deadline passed or memory limit in any step | Fenced | Failed step and error message (REQ-ING-3) | [ADR-0008](../docs/adr/0008-process-documents-with-docling-in-isolated-child-process.md), [sequence 5](sequence.md#5-processing-a-document) |
| `processing` | `pending` | Recovery sweep | Lease (`processing_started_at` + timeout + margin) expired, active, `recovery_count` below the maximum | `enqueue_generation` + 1, `recovery_count` + 1, outbox row | [sequence 6](sequence.md#6-recovery-and-undeliverable-jobs) |
| `processing` | `failed` | Recovery sweep | Lease expired, active, `recovery_count` at the maximum (default 3) | Recorded step, "processing interrupted repeatedly" | [sequence 6](sequence.md#6-recovery-and-undeliverable-jobs) |
| `failed` | `pending` | Retry by a Repo Admin of the repository or a Global Admin | Status `failed` | `enqueue_generation` + 1, `recovery_count` 0, outbox row | REQ-ING-6 (US-10) |

The substates of `processing` are the step recorded in `processing_step` when each step starts, so a failure or interruption always names a step.
`processing_attempt` is never reset; it is the fencing number for every worker write after the claim.

## Activity

Activity (active or inactive) is independent of the processing status.
Claim, recovery sweep, dead-letter consumer and indexing act only on active documents in active repositories (REQ-DOC-7).
A worker that finds its document deactivated at a step boundary or in the indexing transaction writes nothing, acknowledges the message and leaves the status unchanged.
Reactivation is out of scope for the MVP ([MVP scope](../docs/mvp.md)), so the status of an inactive document stays frozen and no endpoint shows it.

## Not in the MVP

`indexed` has no outgoing transition: REQ-ING-2 allows no `indexed → pending`, and retry (REQ-ING-6) applies only to failed documents.
Idempotent reprocessing (REQ-ING-4) therefore covers repeated runs through redelivery, recovery and retry.
Reprocessing indexed documents, which a change of the embedding model needs ([ADR-0009](../docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md), [ADR-0014](../docs/adr/0014-use-bge-m3-as-embedding-model.md)), has no defined transition yet.
