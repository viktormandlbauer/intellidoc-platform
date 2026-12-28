---
status: proposed
date: 2026-12-07
---

# Use BAAI/bge-m3 as the embedding model

## Context and Problem Statement

The vector sub-query of the search index ([ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md)) needs an embedding model that turns passages and queries into vectors.
Constraint C-2 asks for an open multilingual model, run locally (REQ-SRCH-5, assumption A-6), selected with the NFR-3 evaluation set.
That evaluation set does not exist yet, but phase 4 needs a model to store vectors, and the vector dimension fixes the column type.
Which model fills the `embedding` column until the evaluation can be run?

**This is a provisional choice, made by the team before the NFR-3 evaluation set exists.**
The C-2 evaluation confirms or replaces it.

## Decision Drivers

* Queries in one language must find documents in the other, German and English (REQ-SRCH-5).
* Search quality targets of NFR-3: Recall@10 ≥ 0.7 over all queries, expected document in the top 10 for ≥ 90 % of exact-term queries.
* Runs locally on CPU without outbound traffic at run time (A-6); the CPU time per chunk adds to the processing time (NFR-2).
* Licence that allows use in a company without fees.

## Considered Options

* BAAI/bge-m3
* Qwen/Qwen3-Embedding-0.6B
* intfloat/multilingual-e5-base

Excluded without further comparison: jina-embeddings-v3, because its licence (CC BY-NC 4.0) does not allow commercial use, and hosted embedding APIs, because embeddings stay local (A-6).

## Decision Outcome

Chosen option: "BAAI/bge-m3", decided by the team without an evaluation, because it is a widely used multilingual retrieval model under the MIT licence that covers German and English in one vector space and needs no query or passage prefixes.

Facts that the implementation depends on:

* MIT licence; 1024 dimensions, so the column is `embedding vector(1024)` with an HNSW cosine index.
* The model accepts at most 8,192 input tokens; the service is limited to 1,024, because it reserves memory for the longest input (about 10 GB at 8,192, about 2 GB at 1,024).
  Chunks have at most 512 tokens (`CONTRIBUTING.md`); longer input is truncated by the service.
* Dense vectors with CLS pooling, normalized to unit length; the sparse and multi-vector outputs of bge-m3 are not used.
* No query or passage prefixes: the `Embedder` interface keeps its separate operations for queries and passages ([ADR-0009](0009-use-postgresql-with-pgvector-as-search-index.md)), and its adapter sends the same input for both.
* Served by Hugging Face text-embeddings-inference (Apache-2.0) on CPU from its ONNX export, at a pinned model revision that is downloaded when the image is built.
* The chunker counts tokens with the bge-m3 tokenizer, so a chunk is never truncated by the service.

### Consequences

* Good, because one model embeds German and English passages and queries into one space, which the vector sub-query needs for REQ-SRCH-5.
* Good, because the permissive licence and the local service keep documents and queries on the company server.
* Bad, because the choice is not backed by our own evaluation; if the C-2 evaluation picks another model, every document must be reprocessed (ADR-0009), and a different dimension needs a migration.
* Bad, because the model has about 570 million parameters: the embedding service needs about 2 to 3 GB of memory and its image about 3 GB, and on CPU a chunk of 500 to 650 tokens took about 0.6 s on the development machine, which counts toward NFR-2.

### Confirmation

* The `Embedder` contract suite runs against the embedding service in CI, including a check that a German passage is closer to its English translation than to an unrelated German passage.
* The C-2 evaluation with the NFR-3 evaluation set measures Recall@10, the share of exact-term queries with the expected document in the top 10, German–English cross-language queries, and CPU time per chunk; it confirms this ADR (status `accepted`) or replaces it.

## Pros and Cons of the Options

### BAAI/bge-m3

* Good, because it is trained for multilingual retrieval and supports long inputs.
* Good, because it needs no prefixes or instructions.
* Bad, because it is the largest of the three options and the slowest on CPU.

### Qwen/Qwen3-Embedding-0.6B

* Good, because it is a recent multilingual model of similar size with an Apache-2.0 licence.
* Bad, because queries need an instruction prefix, and its support in serving tools on CPU is younger.

### intfloat/multilingual-e5-base

* Good, because it is about half the size (768 dimensions) and faster on CPU.
* Bad, because it accepts only 512 tokens and needs `query:` and `passage:` prefixes; its retrieval quality is expected to be lower.

## More Information

* Model card: <https://huggingface.co/BAAI/bge-m3> (revision `5617a9f61b028005a4858fdac845db406aefb181`).
* Resolves constraint C-2 provisionally; see [`architecture.md`](../architecture.md) §1.1.
