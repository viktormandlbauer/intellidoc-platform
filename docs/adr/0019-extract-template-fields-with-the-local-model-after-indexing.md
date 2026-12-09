---
status: proposed
date: 2026-12-08
---

# Extract template fields with the local model after indexing

## Context and Problem Statement

Users want structured data from their documents: an invoice has an invoice number, a vendor, an invoice date and a total, and users want to find invoices by them (US-20…23).
Which fields a kind of document has is described by an extraction template, defined globally by a Global Admin or for one repository by its Repo Admin, and chosen per document at upload or by the repository's default (REQ-EXT-1…5).
Extraction must not slow down or endanger processing (REQ-ING-1…4, NFR-2), must keep document text inside the deployment (REQ-EXT-6), and its values must be usable for filters, facets, ordering and matching under the permission filter of [ADR-0005](0005-filter-search-by-repository-at-query-time.md) (REQ-SRCH-10…13).
How are templates and values stored, how and when are fields extracted, and how does search use them?

## Decision Drivers

* Typed values: filters, ranges, ordering and facets need numbers and dates, not strings (REQ-SRCH-10…12).
* Templates are written by administrators, not developers: no patterns or code per field (US-20).
* Documents become searchable as fast as before; extraction is retried and recovered on its own (REQ-EXT-6, NFR-2, NFR-7).
* Document text leaves the deployment for extraction only while a Global Admin has enabled the external provider for extraction, whatever the answer provider setting (REQ-EXT-6, REQ-EXT-10, [ADR-0021](0021-allow-the-external-provider-for-extraction-with-a-separate-switch.md)).
* One permission mechanism for search: the `RepositoryScope` (ADR-0005); field conditions only narrow it, like the filters of [ADR-0017](0017-answer-questions-about-saved-contexts-through-filtered-search.md).
* CPU-only baseline: the local model has 2 slots of 4,096 tokens ([ADR-0015](0015-use-qwen3-4b-instruct-as-local-answer-model.md)), shared with answers (NFR-9).
* Manual corrections survive re-extraction (REQ-EXT-9).
* Measurable quality (NFR-10).

## Considered Options

* Engine: the local answer model with output constrained to a JSON schema built from the template
* Engine: patterns (label anchors, regular expressions) per field
* Engine: a key-value or layout model (e.g. Docling's key-value extraction, a document-understanding model)
* When: a separate extraction job after the document is indexed
* When: an additional step of the processing job
* Storage: one typed row per document and field
* Storage: a JSON object of values on the document

## Decision Outcome

Chosen options: "the local answer model with a JSON schema", run as "a separate extraction job after the document is indexed", stored as "one typed row per document and field", because this needs no per-field code, keeps processing and search availability unchanged, and gives search plain typed columns to filter, order and count.

Rules:

1. **Templates.**
   A template has an ID, an optional repository (none: global), name, description, version, active flag and its fields as a JSON array validated by the domain (REQ-EXT-1).
   A field's key and type never change; other changes, added fields and removed fields increase the version (REQ-EXT-2).
   A repository enables global templates in a join table and may point to one available template as its default; deactivating a template clears it as a default and removes it from the available templates, but leaves values in place.
   Permission checks use the access policy of ADR-0005: a global template is changed by a Global Admin, a repository template by a Repo Admin of its active repository (or a Global Admin); a repository template is not found (404) without a role in its repository (REQ-EXT-4).
2. **Assignment and state.**
   A document has an extraction row if and only if it has a template: template ID, the template version of the last extraction, status (`pending`, `extracting`, `extracted`, `failed`), enqueue generation, attempt, recovery count, start time, error message and extraction time.
   Upload creates the row with status `pending` from the chosen or default template in the same transaction as the document (REQ-EXT-5).
   Setting, changing or restarting the template sets `pending` and, if the document is `indexed`, advances the generation and adds an extraction job to the outbox in the same transaction; clearing the template deletes the row and the document's values (REQ-EXT-7).
3. **Job delivery** follows [ADR-0007](0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md) with a job kind: outbox rows and messages carry `process` or `extract`, and the worker dispatches on it.
   The transaction that sets a document `indexed` also queues its extraction if it has a template, so reprocessing re-extracts.
   An extraction job is claimed only if the document and its repository are active, the document is `indexed`, the row is `pending` and the generation matches; writes are fenced by the extraction attempt, the recovery sweep and dead-letter handling apply as for processing, with their own counters (REQ-EXT-6).
   Extraction never changes the processing status: a document is searchable as soon as it is indexed.
4. **Model call.**
   An `ExtractionModel` port sends one chat completion per document to the local model's OpenAI-compatible endpoint, or to the external provider while the `extraction_provider` setting is `external` ([ADR-0021](0021-allow-the-external-provider-for-extraction-with-a-separate-switch.md)).
   The prompt holds the template's field labels, types, choices and instructions, and the document's text chunks in order with page markers, cut to a configurable character budget (default 10,000 characters, the first pages).
   `response_format` carries a JSON schema with, per field key, an object of `source` (the shortest text that states the value, copied as written, at most 100 characters, or null), `value` (string, number, `YYYY-MM-DD` date or one of the choices, or null) and `page` (integer or null), so llama.cpp's grammar sampling produces parseable output.
   The source comes first, so the model copies the text before converting it.
   The timeout per document is configurable (default 5 minutes) and counts against the extraction lease.
5. **Validation.**
   The domain converts each value to its field type (text: trimmed, at most 1,000 characters; number: decimal; date: calendar date; choice: one of the choices, compared case-insensitively) and keeps the page only if it is one of the pages sent; a value that does not fit is stored as empty (REQ-EXT-6).
   The source text is kept only if it occurs in the text sent, compared without whitespace and case, so it cannot be made up; the value's page becomes the page it occurs on, the model's page first.
   The PDF viewer marks each value's source text in the text layer of its page with the same comparison; values set manually have none, and scanned pages without a text layer show no marks.
6. **Values.**
   One row per document and field key holds the template ID, the field type, exactly one of `value_text`, `value_number` (numeric) and `value_date`, the page, the source text and whether it was set manually.
   A successful extraction replaces the document's non-manual values and records the template version in one transaction under the extraction row's lock; manual values are kept (REQ-EXT-9).
   Removing a field from a template deletes its values in the same transaction.
   It also deletes the `fields` chunks of the template's documents, so no removed value stays searchable; the next extraction rebuilds them.
   B-tree indexes on (template, key, typed value) serve conditions, ordering and facets.
7. **Values in matching.**
   After values change, the document gets one chunk of kind `fields` (sequence −1), whose text is the template name and one "label: value" line per value, embedded like other chunks; processing replaces only the chunks of kind `text`.
   Every search sub-query of [ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md) sees this chunk, so a query for an extracted value finds the document (REQ-SRCH-13); the passages for answers and the passage map use only chunks of kind `text`, so sources stay pages of the document.
   A manual change re-embeds the chunk in the request; if the embedding service is unavailable, the chunk is stored without a vector and found lexically.
8. **Field conditions** are part of the `SearchFilter` and compiled into one `EXISTS` on the values per condition inside the permission predicate of every sub-query (ADR-0005, rule 4), so they apply before ranking, counting and facets (REQ-SRCH-10).
   The application checks that each field exists in its template (422) and that the template is global or of a repository in the scope, otherwise the condition matches nothing.
   A search with neither query text nor a positive filter term runs a browse sub-query: the first text chunk of each permitted document, ordered by upload time, capped at a configurable number of documents (default 1,000).
9. **Facets and order.**
   Field facets count the values of the collapsed, filtered result list in the same statement as the hits (REQ-SRCH-11).
   A field order sorts the collapsed list by the typed value, empty values last, then by score (REQ-SRCH-12).
   Each hit carries its template name and values (REQ-SRCH-13).

### Consequences

* Good, because administrators describe fields in words, and the same template works for invoices of any layout and in both languages.
* Good, because documents are searchable as soon as they are indexed; a slow or failed extraction affects only the values.
* Good, because conditions, ordering and facets are plain indexed SQL predicates next to the permission filter, and the permission filter stays the only access mechanism.
* Good, because the same evaluation-driven model choice of ADR-0015 applies, and a better model needs no code change.
* Bad, because extraction occupies one of the two model slots for up to minutes per document, so answers wait longer while many documents are extracted; NFR-9 is measured with and without extraction running.
* Bad, because only the first pages are read; fields that appear only at the end of a long document (e.g. a total on page 12) are missed, which the evaluation (NFR-10) has to show.
* Bad, because a small model can return plausible but wrong values; manual correction (REQ-EXT-9), the page per value and the marked source text in the viewer make this visible and fixable.
* Bad, because the source text adds output tokens per field, so templates with many fields need a larger `max_tokens`.
* Neutral, because the `fields` chunk adds one chunk per extracted document to the index.

### Confirmation

* Domain unit tests: template validation and immutable key and type, value conversion per type, the extraction state transitions and fencing.
* Unit tests of the use cases: permissions per role for templates, document templates and values (404 and 403), upload with default, explicit and no template, re-extraction keeps manual values, removing a field deletes its values.
* `ExtractionModel` contract test against the local model server: the response parses against the template's schema.
* `SearchIndex` contract tests: each operator per type, conditions exclude documents from hits, totals and facets in every sub-query, field facets and ordering, browse without query, and the `fields` chunk found by an exact-term query but never returned as an answer passage or map passage.
* Integration test: upload an invoice with the "Invoice" template, wait for `extracted`, find it by vendor and an amount range.
* NFR-10 evaluation script.

## Pros and Cons of the Options

### Local answer model with a JSON schema

* Good, because one generic prompt serves every template, and grammar-constrained output always parses.
* Good, because the model is already deployed, local and evaluated (ADR-0015).
* Bad, because it costs seconds to minutes of CPU per document and competes with answers.

### Patterns per field

* Good, because it is fast, deterministic and explainable.
* Bad, because administrators would have to write and maintain regular expressions per layout, which US-20 does not want, and a new supplier layout breaks them.

### Key-value or layout model

* Good, because it uses the page layout, not only the text.
* Bad, because generic key-value extraction returns the labels printed on the page, not the template's fields, so a mapping step per template is still needed; a document-understanding model is another large dependency and needs training data.

### Separate extraction job after indexing

* Good, because indexing is not delayed, and extraction is retried, recovered and restarted on its own, also after a template changes.
* Bad, because a second job kind, state and recovery path add code.

### Step of the processing job

* Good, because no new job kind is needed.
* Bad, because every document would wait for the model before becoming searchable, a model failure would fail processing, and re-extraction would mean reprocessing (OCR and embedding) the whole document.

### Typed row per document and field

* Good, because conditions, ranges, ordering and facets use B-tree indexes on typed columns.
* Bad, because a document's values are spread over several rows.

### JSON object on the document

* Good, because a document's values are read in one column.
* Bad, because range conditions and ordering need casts in every query and expression indexes per field, and removing a field means rewriting every document.

## More Information

* Extends [ADR-0007](0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md) (job kinds), [ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md) (`fields` chunks, browse sub-query) and [ADR-0017](0017-answer-questions-about-saved-contexts-through-filtered-search.md) (field conditions are filters).
* Uses the local model of [ADR-0015](0015-use-qwen3-4b-instruct-as-local-answer-model.md); the external provider of [ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md) only while a Global Admin has enabled it for extraction (rule 4 amended by [ADR-0021](0021-allow-the-external-provider-for-extraction-with-a-separate-switch.md)).
* The data model is in [`diagrams/erd.md`](../../diagrams/erd.md), the flow in [`diagrams/sequence.md`](../../diagrams/sequence.md#11-extracting-template-fields).
