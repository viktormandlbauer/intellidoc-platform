# Evaluation – IntelliDoc Platform

This document describes how we measure the quality and speed of search, answers and extraction, and records the results.
Functional correctness is covered by the [tests](testing.md).

> **Status (27 December 2026): no evaluation has been run yet.**
> The labelled evaluation set does not exist, because its source is still open (Q-3).
> The models and thresholds in use are therefore provisional choices.

## 1. Questions and targets

The [requirements](requirements.md#5-non-functional-requirements) define the targets.

| Question | Metric | Target | Requirement |
|---|---|---|---|
| Are exact terms found? | Share of queries with the expected document in the top 10 | ≥ 90 % | NFR-3 |
| Are relevant documents found? | Recall@10 over all queries | ≥ 0.7 | NFR-3 |
| Do answers cite the right page? | Recall and precision of cited pages | None set | AC-13.1 |
| Does the system decline when the corpus has no answer? | Share of unanswerable questions without an answer | None set; AC-13.7 expects all | AC-13.7 |
| Is search fast enough? | P95 with 5 concurrent users for 5 minutes | ≤ 3 s | NFR-1 |
| Is processing fast enough? | Mean time per PDF of about 20 pages | ≤ 3 min digital, ≤ 6 min scanned | NFR-2 |
| Are answers fast enough? | P95 with the local model, one user | ≤ 60 s | NFR-9 |
| Are fields extracted correctly? | Exact values; wrongly filled fields | ≥ 85 %; ≤ 5 % | NFR-10 |

## 2. Evaluation data

| Data set | Minimum content | Status |
|---|---|---|
| Corpus | 200 PDFs, about 4,000 pages, at least 10 % scanned | Missing |
| Search queries | 30 in German and English, including 10 exact terms and 10 paraphrases | Missing |
| Answerable questions | 10, each with the expected document and page | Missing |
| Unanswerable questions | 5 | Missing |
| Processing set | 5 digital and 5 scanned PDFs of about 20 pages | Missing |
| Invoices | 20 in German and English, at least 5 scanned, with expected values | Missing |

Rules for building the set:

- Use public or properly anonymised documents. The repository is public, so commit only a manifest with sources and checksums, not the PDFs.
- Write the questions and expected pages by hand from the documents, before looking at the system's results.
- A second person checks the labels.
- Keep about a third of the cases aside. Tune with the rest and report the final result on the cases set aside.
- Include hard cases: scans, tables, similar contracts, and questions asked in the other language.

## 3. Measuring answers

[`scripts/evaluate_rag.py`](../scripts/evaluate_rag.py) sends each question to `POST /api/v1/answers` and compares the returned pages with the expected ones.

### Input

One JSON object per line, with the question and the expected pairs of document ID and page.
An empty list marks a question that the corpus cannot answer.

```jsonl
{"question":"When does the contract expire?","expected":[["replace-with-document-uuid",2]]}
{"question":"Wie hoch ist der nicht angegebene Rabatt?","expected":[]}
```

Document IDs are created at upload, so they differ between installations.

### Run

1. Upload the corpus and wait until every document is `indexed`.
2. Log in through `POST /api/v1/auth/token` as a test user with access to exactly this corpus.
3. Set the returned token as `INTELLIDOC_EVAL_TOKEN` and run the script while no document is being processed:

   ```sh
   uv run python scripts/evaluate_rag.py cases.jsonl
   ```

The token is valid for 60 minutes by default, so extend `INTELLIDOC_TOKEN_LIFETIME_MINUTES` for long runs.
Compare only runs with the same cases, corpus and user permissions.

### Output

| Metric | Meaning |
|---|---|
| `page_recall` | Share of the expected pages that were given to the model |
| `reciprocal_rank` | 1 divided by the rank of the first expected page |
| `precision_top_5` | Share of expected pages among the first five pages |
| `cited_page_precision` | Share of cited pages that were expected |
| `cited_page_recall` | Share of expected pages that were cited |
| `abstained` | Share of unanswerable questions without an answer |
| `latency_s` | Mean time per question |
| `semantic` | Share of questions that used vectors; below 1 means the embedding service was too slow or unavailable |

### Limits

- The script does not judge whether the text of an answer is correct. A person must check that against the source.
- It cannot see relevant pages that were not given to the model.
- It reports the mean time. NFR-9 needs the 95th percentile over three runs per question.

## 4. What is still missing

| Measurement | Requirement | Tool |
|---|---|---|
| Top-10 hits and Recall@10 of `POST /search` | NFR-3 | Missing |
| Correctness of the answer text | US-13 | Manual review with a short rubric |
| Load test | NFR-1 | Missing |
| Processing time | NFR-2 | Missing |
| 95th percentile of the answer time | NFR-9 | Extension of `evaluate_rag.py` |
| Field extraction | NFR-10 | Missing |

### Known risk: paraphrases in document search

Document search compares the meaning of a query only with a document's **extracted field values**, not with its full text.
A document without a template is found by keywords and exact terms, but not by a paraphrase.
An [integration test](../tests/integration/test_search.py) confirms this behaviour.
Answers are not affected, because they use the vectors of the text passages.

This conflicts with AC-7.2 and with step 7 of the [demo scenario](mvp.md#2-demo-scenario-the-complete-use-case) for documents without a template.
Measure paraphrase queries with and without templates, then either adapt the search or change the requirement.

## 5. Results

### Single observations

These values were noted during development on the development machine.
They are no evaluation and do not show that a target is met.

| Observation | Value | Source |
|---|---|---|
| Local answer to one German question with three passages | About 10 s | [ADR-0015](adr/0015-use-qwen3-4b-instruct-as-local-answer-model.md) |
| Embedding one chunk of 500 to 650 tokens | About 0.6 s | [ADR-0014](adr/0014-use-bge-m3-as-embedding-model.md) |
| Extracting the fields of one generated invoice (three tested) | About 9 s | [AI usage, section 20](ai-usage.md) |

### Evaluation runs

Add one row per run and keep older rows.

| Date | Commit | Hardware, workers | Answer model | Exact term in top 10 | Recall@10 | Cited page recall | Abstained | Answer P95 | Search P95 |
|---|---|---|---|---|---|---|---|---|---|
| – | – | – | – | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured |

## 6. Decisions that depend on the results

| Provisional choice | Current value | Confirmed or replaced by |
|---|---|---|
| Embedding model | BAAI/bge-m3 ([ADR-0014](adr/0014-use-bge-m3-as-embedding-model.md)) | Recall@10, cross-language queries |
| Local answer model | Qwen3-4B-Instruct-2507 ([ADR-0015](adr/0015-use-qwen3-4b-instruct-as-local-answer-model.md)) | Cited pages, answer correctness, answer time |
| Minimum similarity in search | 0.5 | Recall@10 and unrelated hits |
| Minimum similarity for answers | 0.55 | Balance between `page_recall` and `abstained` |
| Passages per answer | 5 | `page_recall` and answer time |
| Reranker | Off | `reciprocal_rank` and answer time with and without it |
| Passage summaries | Off | `page_recall` and processing time with and without them |

Change one setting at a time and repeat the same cases.
Changing the embedding model requires reprocessing every document.
Record a changed default in the related ADR and in `.env.example`.
