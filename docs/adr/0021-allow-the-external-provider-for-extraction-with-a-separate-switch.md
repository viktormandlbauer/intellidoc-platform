---
status: proposed
date: 2026-12-09
---

# Allow the external provider for extraction with a separate switch

## Context and Problem Statement

[ADR-0019](0019-extract-template-fields-with-the-local-model-after-indexing.md) extracts template fields only with the local answer model, which on CPU takes up to minutes per document and occupies one of its two slots, so answers wait while documents are extracted (NFR-9, NFR-10).
[ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md) already lets a Global Admin send answers to an external OpenAI-compatible provider whose connection the operator configures.
Extraction sends far more than an answer does: up to the extraction text budget (default 10,000 characters, the first pages) of every document that has a template, in the background, also for documents uploaded later, not only when a user asks.
Should extraction be able to use the external provider, and how is that switched on and off?

## Decision Drivers

* Document text leaves the deployment only by a conscious decision of a Global Admin; off by default and revocable with effect on the next job (REQ-EXT-6, REQ-EXT-10).
* Sending passages for answers and sending the first pages of every document are different decisions with different data protection weight.
* No single configuration mistake sends text out: an operator-configured connection and a Global Admin's setting are both needed, as in ADR-0010.
* The API key stays deployment configuration; it is never stored in the database, returned or logged (NFR-4).
* Extraction stays an asynchronous worker job with the timeout, recovery and fencing of ADR-0019.
* No new port or protocol: the `ExtractionModel` adapter is the same OpenAI-compatible client.

## Considered Options

* Local model only (ADR-0019 as before)
* The answer provider setting of ADR-0010 also selects the extraction model
* A separate system-wide setting `extraction_provider`, with the same connection

## Decision Outcome

Chosen option: "A separate system-wide setting `extraction_provider`, with the same connection", because it removes the CPU bottleneck of extraction where the organisation accepts it, while keeping the decision to send whole first pages separate from the decision to send answer passages.

Rules:

1. **Setting.** `extraction_provider` (`local` or `external`) is a row of the system settings like `answer_provider`, created as `local` with no `updated_by` by a migration and checked by its own constraint.
   Only a Global Admin reads and changes it (`GET`/`PUT /api/v1/settings/extraction-provider`); others get 403, enabling without a configured connection returns 409, and setting `local` is always possible.
   Each change stores who made it and when and is logged as a security-relevant event; the health endpoint shows the active provider, as for answers.
2. **Connection.** Extraction uses the external connection of ADR-0010 (base URL and API key), with an optional own model (`INTELLIDOC_EXTERNAL_EXTRACTION_MODEL`, default: the answer model), because extraction needs structured output and benefits from a different model than answers.
   The API and the worker get the same connection variables; the API uses them only to show the connection and to refuse enabling without one.
3. **Effect per job.** The worker reads the setting for every extraction job after claiming it, without a cache, so a change takes effect with the next job; a job already sent to a model finishes there.
   It fails closed: if the setting cannot be read, the extraction fails with "the extraction provider cannot be determined"; if the setting names a provider without a connection in this worker, it fails with a message naming that, and the other provider is never used instead.
   Failed extractions can be restarted (REQ-EXT-7).
4. **What leaves the server.** While enabled, per document the template's field labels, types, choices and instructions and the document's text up to the text budget, with page markers, over TLS; never vectors, values of other documents or credentials.
   Answers keep their own setting; embeddings stay local.
5. **Model call.** Unchanged from ADR-0019, rule 4, apart from the endpoint: one chat completion with a strict `json_schema` response format, so the provider's model must support structured output; values are validated by the domain as before.

### Consequences

* Good, because extraction no longer competes with answers for the local model's slots when it is enabled, and a larger model can fill fields more accurately.
* Good, because a Global Admin can enable external answers without sending whole first pages, or the reverse.
* Good, because the confirmation of ADR-0010 carries over: both an operator's connection and a Global Admin's setting are needed.
* Bad, because enabling sends the first pages of every document with a template to a third party, also for documents uploaded later; the Global Admin must check the provider's data processing terms, retention and location first.
* Bad, because the worker now holds the provider's API key and has outbound access while either setting is external.
* Bad, because a provider's structured output differs between models; each provider and model needs the `ExtractionModel` contract run.
* Neutral, because values extracted before a switch are not re-extracted; a restart (REQ-EXT-7) extracts a document again with the current provider.

### Confirmation

* Unit tests: `extraction_provider` is `local` after installation; only a Global Admin reads or changes it (403); enabling without a connection returns 409; the next job after enabling sends the document text to the external model only and after disabling to the local one only; an unreadable setting or a provider without a worker connection fails the job without any model call; answers and extraction switch independently.
* Contract tests of `SystemSettings`: the default row, writes with who and when, and the check constraint, in memory and PostgreSQL.
* The `ExtractionModel` contract runs against each supported provider and model.

## Pros and Cons of the Options

### Local model only

* Good, because no document text ever leaves the server.
* Bad, because extraction on CPU is slow and delays answers (NFR-9), which is what prompted this decision.

### The answer provider setting also selects the extraction model

* Good, because there is one switch and no new setting.
* Bad, because enabling faster answers would also send the first pages of every document out, a much larger decision that a Global Admin might not intend.

### A separate setting with the same connection

* Good, because each decision is made, visible and revocable on its own.
* Neutral, because the settings page shows two switches instead of one.

## More Information

* Amends [ADR-0019](0019-extract-template-fields-with-the-local-model-after-indexing.md), rule 4, which named the local model as the only extraction model.
* Requirements: REQ-EXT-6 and REQ-EXT-10 (US-25).
