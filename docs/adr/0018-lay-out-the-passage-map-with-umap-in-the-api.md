---
status: proposed
date: 2026-12-08
---

# Lay out the passage map with UMAP in the API

## Context and Problem Statement

Semantic search and answers rank passages by the cosine similarity of 1024-dimensional embeddings (ADR-0009, ADR-0014), which users cannot see.
US-19 asks for a map of the passages a user may read, in two dimensions, in which a question can be placed next to its most similar passages (REQ-MAP-1…3).
The permission filter must stay in one place and be evaluated on every request ([ADR-0005](0005-filter-search-by-repository-at-query-time.md)).
Where and how are the vectors projected to two dimensions?

## Decision Drivers

* Groups of passages with similar meaning must be visible; that is what the map is for (US-19).
* A question must land in the same map without moving the passages (REQ-MAP-2, REQ-MAP-3).
* Only passages the Principal may currently search are read, projected and returned (REQ-ACL-5, REQ-ACL-6).
* The vectors never leave the API: a response carries positions, not embeddings.
* Response time for a few thousand passages on the API's CPU, and a small image and start-up cost for a Should feature.

## Considered Options

* UMAP in the API, fitted per set of passages and cached
* PCA in the API with numpy
* UMAP in the browser on vectors sent by the API
* Positions computed by the worker at indexing time

## Decision Outcome

Chosen option: "UMAP in the API, fitted per set of passages and cached", because it is the only option that shows the groups of meaning clearly and still keeps vectors and the permission filter on the server.

1. The use case reads the scope like search does, without a cache, and loads the embedded passages of that scope through the search index: active, indexed documents in active repositories, the most recently uploaded documents first, at most 2,000 passages (REQ-MAP-2).
2. An outbound adapter (`PassageLayout`) projects the vectors with UMAP (cosine metric, fixed random seed) and computes the cosine similarities of a question in the full 1024 dimensions. The application layer stays free of numpy, numba and umap (import contract).
3. The adapter caches the fitted model per set of vectors (fingerprint of the vectors, a few entries, least recently used first). A question is placed with the cached model's `transform`, so the passages keep their positions (REQ-MAP-2). Only one layout is fitted at a time.
4. The cache holds positions of passages the requesting Principal was allowed to read; an entry is only ever returned for exactly the same set of vectors, so it cannot show a passage to a user who could not read it.
5. Importing umap compiles numba code (about 25 s) and the first fit another 8 s. The API imports umap only in the adapter and warms it up in a background thread after start, so start-up and health checks are not delayed.
6. Similarities and thresholds in the response are those of the full vectors; the response and the page say that distances in the picture are not to scale.

### Consequences

* Good, because groups of similar passages and cross-language neighbours are clearly visible, which is the point of US-19.
* Good, because positions are stable between requests, so placing several questions compares them in the same picture.
* Good, because vectors and the permission filter stay on the server.
* Bad, because umap-learn adds numba, llvmlite, pynndescent and scikit-learn to the image of API, worker and migration job.
* Bad, because the first map after a start can take up to about 35 s while the warm-up runs, and fitting 2,000 passages takes a few seconds of CPU in the API process.
* Bad, because UMAP is not linear: distances between groups mean nothing, and the picture can mislead if read as a measurement.

### Confirmation

Unit tests check scope, 404 and the question placement with an in-memory layout; a contract test checks that the Postgres index returns only passages of the scope, newest documents first, capped; an adapter test checks the UMAP layout's shapes, its cache and small inputs.

## Pros and Cons of the Options

### UMAP in the API

* Good, because it keeps local neighbourhoods, so groups of meaning show clearly.
* Good, because `transform` places new points in a fitted map.
* Bad, because of the numba dependency and its compile time.

### PCA in the API with numpy

* Good, because it needs no new dependency, is instant and deterministic, and is linear, so distances keep some meaning.
* Bad, because two linear components of 1024 dimensions explain little of the variance: groups overlap in a single cloud and the map shows almost nothing.

### UMAP in the browser

* Good, because the API needs no new dependency.
* Bad, because the API would send the raw vectors, about 4 KB per passage, and they would leave the server.
* Bad, because fitting thousands of passages in the browser is slow on weak devices.

### Positions computed by the worker

* Good, because a request would only read stored positions.
* Bad, because a projection depends on all passages it contains: one global map would have to be recomputed with every indexed document, and it would mix repositories a user may not read into the layout of what they can.

## More Information

* Extends [ADR-0005](0005-filter-search-by-repository-at-query-time.md) (the map reads the scope like search) and [ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md) (the vectors it projects).
* `scripts/plot_embeddings.py` writes the same map as a standalone page for illustrations, outside the platform.
