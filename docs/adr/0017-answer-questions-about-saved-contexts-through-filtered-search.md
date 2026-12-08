---
status: proposed
date: 2026-12-08
---

# Answer questions about saved contexts through filtered search

## Context and Problem Statement

Search and answers run over all repositories a Principal may search, optionally restricted to some of them (REQ-SRCH-1, REQ-ANS-1).
Users want a pipeline instead: first narrow the candidates with filters (US-17), pick documents from one or more repositories into a named context, then ask any number of questions about only those documents (US-18).
The permission filter must stay in one place ([ADR-0005](0005-filter-search-by-repository-at-query-time.md)), answers must keep using only the search path ([ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md)), and access changes must still take effect with the next request (REQ-ACL-6).
How are filters applied, how is a context stored, and how is a question about a context answered?

## Decision Drivers

* Filters narrow hits, hit counts, excerpts and facets, never widen them (REQ-SRCH-7, REQ-ACL-5).
* A context never grants access: a document the owner can no longer read drops out of reading and answering at once, and comes back if access is restored (REQ-CTX-3, REQ-ACL-6).
* One retrieval path for search, answers and answers about a context (REQ-ANS-3, REQ-CTX-4).
* No answer without a relevant passage, also in a context (REQ-ANS-4).
* Answer time with the local model on CPU (NFR-9): the prompt budget of ADR-0010 stays as it is.
* A context survives reloads and can be reopened later (US-18).

## Considered Options

* Saved contexts that store document IDs, answered by the filtered passage search
* Selection held only by the client and sent with every question
* Saved contexts that copy the selected chunks at selection time
* Whole documents of the context in the prompt instead of retrieval

## Decision Outcome

Chosen option: "Saved contexts that store document IDs, answered by the filtered passage search", because it adds a filter, not a second retrieval path, and the access check of ADR-0005 applies unchanged to every question.

Rules:

1. **Filters are part of the query.**
   A `SearchFilter` (document IDs, uploader IDs, name substring, upload time range, the sub-queries to run and an optional minimum similarity) is passed to both `SearchIndex` operations.
   Its predicates are added to the permission predicate inside **every** sub-query (ADR-0005, rule 4), so filtering happens before ranking, counting and facets.
   The `RepositoryScope` remains the only permission mechanism; a filter can only narrow it.
2. **Match kinds.**
   A search runs any non-empty combination of the keyword, exact-term and semantic sub-queries of [ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md); without the semantic sub-query the query is not embedded.
   A requested minimum similarity takes effect only if it is higher than the configured one, so search and the relevance rule of answers (REQ-ANS-4) can only become stricter.
3. **Facets** count the documents of the filtered, collapsed result list per repository and per uploader in the same statement as the hits, so they obey the same filters and scope.
4. **A context stores document IDs only**, with owner, name and timestamps; no chunks, no roles and no copy of document metadata.
   It holds at most 100 documents.
   It is private to its owner: for anybody else, Global Admins included, it does not exist (404), and the owner deletes it physically, since it holds no document data.
5. **Adding a document** requires the Reader role in the document's active repository and an active document (`require_document_role`); otherwise 404.
   Removing is always allowed.
6. **Reading a context** lists the selected documents that are active, in an active repository and readable by the owner now, and counts the others as not available, without naming them.
   The stored selection is never changed by access changes.
7. **A question about a context** is answered by the same use case as `/answers`: the scope is computed from the owner's current roles as in ADR-0005, and the context's document IDs become the `SearchFilter`'s document IDs.
   Relevance rule, prompt, provider selection and limits of ADR-0010 apply unchanged.
   If no selected document is currently available, no answer is available, without retrieval.
8. Questions are independent: there is no conversation history, and answers are not stored.

### Consequences

* Good, because the permission filter, the relevance rule and the prompt builder stay in one place each, and every new feature goes through them.
* Good, because revoking a role or deactivating a document affects contexts without touching them.
* Good, because the filter predicates are plain SQL on joined `documents` columns; no reindexing and no index change is needed.
* Bad, because a context can silently shrink when access is lost; the response counts the documents that are not available, so the owner notices.
* Bad, because the vector sub-query filters many documents away after the approximate nearest-neighbour step for very narrow filters; pgvector's iterative HNSW scans (ADR-0005, ADR-0009) cover this, and the contract test checks that a narrow document filter still finds its vector match.
* Neutral, because the count of unavailable documents tells the owner only that a document they once could read is gone, which they knew already.

### Confirmation

* `SearchIndex` contract tests: each filter excludes documents from hits, totals and facets for keyword, exact-term and vector matches; a disabled sub-query contributes nothing; a lower minimum similarity has no effect.
* Unit tests of the context use cases: private to the owner (404 for others, Global Admin included), 404 when adding a document without a role, the 100-document limit, unavailable documents counted after a role is revoked or the document is deactivated, and no model call for an empty or unavailable context.
* Integration test: carol adds D1 to a context, alice revokes carol's role, carol's next question about the context has no source from D1 (as AC-13.4).

## Pros and Cons of the Options

### Saved contexts that store document IDs

* Good, because access is evaluated on every request, as for search.
* Good, because the context is small and survives reloads and devices.
* Bad, because it adds two tables and endpoints to create, rename, change and delete contexts.

### Selection held only by the client

* Good, because no new tables or endpoints are needed, only the document filter.
* Bad, because a selection is lost with the browser's storage and cannot be reopened on another device, which US-18 asks for.

### Saved contexts with copied chunks

* Good, because answering needs no join with the documents.
* Bad, because copies outlive deactivation and role changes unless every such change also updates every context, which contradicts REQ-ACL-6 and REQ-DOC-7.
* Bad, because reprocessing a document would leave stale copies.

### Whole documents in the prompt

* Good, because the model sees everything the user selected.
* Bad, because a single 20-page PDF exceeds the token budget of the local model many times (ADR-0010, ADR-0015), and NFR-9 could not be met.
* Bad, because it bypasses the relevance rule of REQ-ANS-4.

## More Information

* Extends [ADR-0005](0005-filter-search-by-repository-at-query-time.md) (filters are applied next to the scope, rule 4) and [ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md) (answers about a context use the same retrieval and prompt).
* The data model is in [`diagrams/erd.md`](../../diagrams/erd.md).
