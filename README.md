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

## Documentation

| File | Content |
|---|---|
| [MVP](docs/mvp.md) | Scope, demo, and implementation plan |
| [Requirements](docs/requirements.md) | User stories, acceptance criteria, and performance targets |
| [Architecture](docs/architecture.md) | System context, containers, search and citations, and design trade-offs |
| [Diagrams](diagrams/use-case.md) | MVP use cases. See also the [sequences](diagrams/sequence.md), [processing status](diagrams/state.md) and [ERD](diagrams/erd.md); the component diagrams are in the [architecture](docs/architecture.md#4-level-3--components). |
| [Architecture decisions](docs/adr/README.md) | Decisions and alternatives |
| [Hosting](docs/hosting.md) | Installation, sizing, network, settings, backups, and updates |
| [Testing](docs/testing.md) | Test levels, traceability, results, and gaps |
| [Evaluation](docs/evaluation.md) | Measuring search, answer, and extraction quality |
| [Contributing](CONTRIBUTING.md) | Project status, repository layout, tooling, and conventions |
| [AI usage](docs/ai-usage.md) | Prompts, results, and team review |
