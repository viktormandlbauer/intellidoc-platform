# IntelliDoc Platform

IntelliDoc is a self-hosted HTTP API for finding PDFs by keyword or meaning.
It uses OCR to make scans searchable and answers questions with page-level sources.
Search and answers use the reader's current repository permissions.

Teams upload PDFs and track their processing status.
A pool of workers extracts and indexes content in the background.
Upload, processing, embedding and answer generation run as separate services, so processing capacity grows by adding workers, and a failing or overloaded worker or answer model does not take down search, upload or download.
Models run locally by default. An optional external answer provider requires a Global Admin to enable it.

| Role | Main tasks |
|---|---|
| Reader | Search, ask questions, and download documents. |
| Contributor | Upload PDFs, check processing status, and deactivate their own uploads. |
| Repo Admin | Manage repository membership and deactivate any document in the repository. |
| Global Admin | Manage users and repositories, appoint Repo Admins, and configure system settings. |

## Quick start

You need Docker with Compose and internet access for the first build, which downloads the models.

```sh
cp .env.example .env       # set the values marked "Required"
docker compose up --build
```

Then open <http://localhost:8080> and log in with the bootstrap credentials from `.env`.
Swagger UI is at <http://localhost:8000/docs>.
The stack has no TLS yet, so keep it on a trusted network; see [hosting](docs/hosting.md) for sizing, backups and operation.

## Project status

The API, the processing pipeline, search, answers, field extraction and the web client work end to end.
TLS, API keys and restarting failed documents are still missing, and search and answer quality has not been evaluated.
[MVP status](docs/mvp.md#9-implementation-status) has the details.

## Search by meaning

Document search embeds the extracted field values together in template order, including manual corrections.
Full-text and exact searches also cover the original PDF text, template name, and field labels.
Documents without a field vector remain searchable by those two methods.
Answers and the passage map use separate passage vectors enriched with document and section context.

Existing field vectors may include the template name and labels. Restart extraction to refresh those vectors with values alone.
This re-runs the configured extraction model and preserves manual corrections.

## Passage retrieval and citations

The worker splits passages at PDF page boundaries and embeds the document name, section headings and passage text together.
Only page text is used as evidence. The viewer highlights a matching quotation or, for scans, the passage rectangles.
Unlocatable content, including a multi-page object without usable page spans, can be omitted from the index.

Migration `0011` preserves existing rows. They keep their old vectors and page assignments until refreshed.
After rebuilding the stack and applying migrations, run the following command with one or more document UUIDs.

```sh
docker compose run --rm worker python -m intellidoc_platform.bootstrap.worker --refresh-passages DOCUMENT_ID
```

The worker parses the original PDF and swaps the text passages in one transaction after successful embedding.
This changes passage IDs. The command skips inactive documents, current indexes, and documents with individually saved passages.
With passage summaries enabled, the command also upgrades page-aware passages that lack summaries. If summary generation fails, the refresh keeps the previous passages and can be retried. The command returns a nonzero exit code for skips or failures. Extracted fields and document status are preserved.

| Setting | Default | Effect |
|---|---|---|
| `INTELLIDOC_ANSWER_CANDIDATES` | 40 | Maximum hybrid candidates before relevance filtering |
| `INTELLIDOC_ANSWER_MAX_PASSAGES` | 5 | Maximum passages in the prompt, including neighboring context |
| `INTELLIDOC_RERANKER_ENABLED` | false | Set to `true` and rebuild the app image to bundle [BGE reranker v2 M3](https://huggingface.co/BAAI/bge-reranker-v2-m3). The API loads the model on first use and falls back to hybrid order when busy or unavailable. |
| `INTELLIDOC_PASSAGE_SUMMARY` | false | Add one local model summary per PDF to the embedding context during processing. |
| `INTELLIDOC_CITATION_REVIEW` | true | For local answers, request a second local assessment with a 20-second timeout. The UI flags negative or unconfirmed citations. |

The API checks each proposed quote against the cited passage after normalizing whitespace.
The support judgment comes from a model and can be wrong. Review the highlighted evidence for important claims.
Single-passage selections never expand beyond the selected passages.

## Documentation

| File | Content |
|---|---|
| [MVP](docs/mvp.md) | Scope, demo, and implementation plan |
| [Requirements](docs/requirements.md) | User stories, acceptance criteria, and performance targets |
| [Architecture](docs/architecture.md) | System context, containers, and design trade-offs |
| [Diagrams](diagrams/use-case.md) | MVP use cases. See also the [sequences](diagrams/sequence.md), [processing status](diagrams/state.md) and [ERD](diagrams/erd.md); the component diagrams are in the [architecture](docs/architecture.md#4-level-3--components). |
| [Architecture decisions](docs/adr/README.md) | Decisions and alternatives |
| [Hosting](docs/hosting.md) | Installation, sizing, network, backups, and updates |
| [Testing](docs/testing.md) | Test levels, traceability, results, and gaps |
| [Evaluation](docs/evaluation.md) | Measuring search, answer, and extraction quality |
| [Contributing](CONTRIBUTING.md) | Repository layout, tooling, and conventions |
| [AI usage](docs/ai-usage.md) | Prompts, results, and team review |
