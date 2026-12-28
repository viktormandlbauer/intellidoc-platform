# Contributing to the IntelliDoc Platform

This file describes how the repository is organised and which conventions apply to code and documentation.
What the system does and why is in the [README](README.md) and [`docs/`](docs/).
The conventions here are easy to change: change them in the same pull request that needs the change.
Anything hard to reverse is recorded as an architectural decision in `docs/adr/` instead.

## Project status

The API, the processing pipeline, search, answers, field extraction and the web client work end to end.
TLS, API keys and restarting failed documents are still missing, and search and answer quality has not been evaluated.
[MVP status](docs/mvp.md#9-implementation-status) has the details.

Phases 2 to 4 ([`mvp.md`](docs/mvp.md) §7) and the search and answer parts of phase 5 exist: PostgreSQL, RustFS, RabbitMQ, the embedding service, the answer model service, the migration job, the API with login, users, repositories, roles and documents (upload, list, download, deactivate), the outbox relay, the processing worker, permission-filtered hybrid search (`POST /api/v1/search`) generated answers with page-level sources (`POST /api/v1/answers`) and the external provider a Global Admin enables separately for answers and extraction (`/api/v1/settings/answer-provider` and `/extraction-provider`, US-16, US-25).
Uploaded documents are converted, chunked, embedded and indexed; the evaluation set and the load tests of phase 5 follow.
The web client (`web/`, [ADR-0013](docs/adr/0013-build-web-client-with-react-typescript-and-vite.md)) covers every role's workflows for the demo; it is served with the API on one origin over plain HTTP until phase 6 adds TLS to it as the reverse proxy of [ADR-0016](docs/adr/0016-use-caddy-as-reverse-proxy.md).
Folders and services of later phases are listed below but do not exist yet.

## Repository layout

```text
README.md, CONTRIBUTING.md
pyproject.toml, uv.lock        one Python package for the API and the worker
compose.yaml                   the services of architecture.md §3
.env.example                   every configuration variable, with comments
alembic.ini                    Alembic CLI configuration for creating new migrations
docker/                        Dockerfiles (API/worker, embedding service, answer model, web client), Caddy config
web/                           web client: React, TypeScript, Vite, Mantine (ADR-0013); see below
src/intellidoc_platform/       application code, see below
tests/
  unit/                        domain and use cases with in-memory adapters
  contract/                    one suite per port, run against the in-memory and the real adapter
  integration/                 against the running containers, incl. the permission tests
evaluation/                    search and answer evaluation set (queries, questions, expected documents and pages), scripts, corpus manifest
docs/                          requirements, MVP, architecture, ADRs, AI usage
scripts/                       repository tooling, e.g. check_ids.py, export_openapi.py
.github/workflows/             CI
```

The application code is structured as ports and adapters:

```text
src/intellidoc_platform/
  domain/          entities, value objects, access policy, status transitions; no framework imports
  application/     use cases and port definitions (typing.Protocol)
  adapters/
    inbound/
      http/        FastAPI routers, request/response schemas, error mapping
      worker/      job consumer
    outbound/
      postgres/    metadata repositories, outbox, system settings (SystemSettings)
      search/      SearchIndex (PostgreSQL with pgvector)
      storage/     ObjectStore (S3 API)
      pdf/         PdfValidator (PDFium) for uploads
      queue/       JobPublisher (RabbitMQ)
      embedding/   Embedder (HTTP client to the embedding service)
      language/    LanguageDetector (lingua) for the text-search configuration of chunks
      answer/      AnswerModel (OpenAI-compatible chat completions)
      parsing/     DocumentParser (Docling in a child process)
      auth/        Authenticator, TokenIssuer, PasswordHasher, ApiKeyHasher
      system/      Clock
      memory/      in-memory adapters for unit and contract tests
  bootstrap/       composition root per process (api, worker, migration job), reads configuration
```

Database migrations are Alembic revisions in `adapters/outbound/postgres/migrations/versions/`.
The one-shot migration job (`python -m intellidoc_platform.bootstrap.migrate`) applies them, creates the object store bucket if it is missing, and then bootstraps the first Global Admin.

**Dependency rule:** `domain` imports nothing from `application` or `adapters`; `application` imports only `domain`; adapters are wired to ports only in `bootstrap`.
Neither `domain` nor `application` imports FastAPI, SQLAlchemy, AMQP, S3 or Docling libraries.
import-linter enforces this in CI; the contracts are in `pyproject.toml` and list each forbidden library, so add a new infrastructure library there when you add it.

The web client is a single-page app that uses only the public API:

```text
web/
  openapi.json     copy of the API's OpenAPI specification (scripts/export_openapi.py)
  src/api/         schema.d.ts generated from openapi.json, the fetch client (bearer token, 401 handling), shared queries
  src/auth/        login state and the role checks that decide which controls are shown
  src/pages/       one component per route: search and answers, passage map, repositories, documents, PDF viewer, users, settings
  src/search/      filter state of the search and the context mutations of the search-and-ask pipeline
  src/map/         geometry, thresholds and colours of the passage map
  src/components/  layout, the panels of a repository (documents and upload, members, settings), search filters, context and answers, the passage map chart
```

Test corpus PDFs are not committed while their source is still open; `evaluation/` holds a manifest and a script that downloads them.

## Tooling

| Purpose | Tool |
|---|---|
| Python version | 3.13 (`requires-python` in `pyproject.toml`, `.python-version`, the image in `docker/app.Dockerfile`) |
| Dependencies and virtual environment | uv (`pyproject.toml`, `uv.lock` committed) |
| Linting and formatting | ruff |
| Static type checking | mypy in strict mode for `src/` |
| Tests | pytest |
| Database migrations | Alembic |
| Object store client | boto3 (S3 API, [ADR-0011](docs/adr/0011-store-originals-in-rustfs.md)) |
| PDF validation of uploads | pypdfium2 (PDFium; Apache-2.0 or BSD-3-Clause), as required by [ADR-0012](docs/adr/0012-validate-uploads-before-storing-original-and-metadata.md); Docling uses PDFium too |
| Message broker client | pika (AMQP 0-9-1, publisher confirms, [ADR-0007](docs/adr/0007-deliver-processing-jobs-via-rabbitmq-with-transactional-outbox.md)) |
| Document conversion and chunking | Docling with `HybridChunker` (at most 512 tokens of the bge-m3 tokenizer per chunk, headings included; headings without body text kept as chunks), OCR with Tesseract (German and English), [ADR-0008](docs/adr/0008-process-documents-with-docling-in-isolated-child-process.md); its models and the tokenizer are downloaded when the image is built, so the deployment needs no internet access |
| Embedding service | Hugging Face text-embeddings-inference on CPU serving BAAI/bge-m3 ([ADR-0014](docs/adr/0014-use-bge-m3-as-embedding-model.md)), built from `docker/embedding.Dockerfile` with the model in the image and the input limited to 1,024 tokens to bound its memory; called with httpx2 |
| Local answer model service | llama.cpp server on CPU serving Qwen3-4B-Instruct-2507 in a 4-bit GGUF quantisation ([ADR-0015](docs/adr/0015-use-qwen3-4b-instruct-as-local-answer-model.md)), built from `docker/answer-model.Dockerfile` with the model in the image; called through its OpenAI-compatible chat completions API with httpx2 ([ADR-0010](docs/adr/0010-generate-answers-locally-with-opt-in-external-provider.md)). CI builds the same image with a small model (`.github/compose.ci.yaml`) |
| Vector column | pgvector's SQLAlchemy type (`pgvector` package) |
| Child-process memory monitoring | psutil |
| Language detection of chunks | lingua ([ADR-0009](docs/adr/0009-use-postgresql-with-pgvector-as-search-index.md)): German and English get their text-search configuration, everything else `simple` |
| PyTorch | CPU-only wheels from the PyTorch index (`[tool.uv.sources]` in `pyproject.toml`), so the image carries no CUDA libraries |
| Dependency rule | import-linter |
| Dependency vulnerabilities | pip-audit for Python packages, Trivy for everything installed in the app and embedding images, Dependabot for updates ([`.github/dependabot.yml`](.github/dependabot.yml)) |
| Markdown | markdownlint-cli2 ([`.markdownlint-cli2.yaml`](.markdownlint-cli2.yaml)), lychee for links |
| Requirement and ADR IDs | [`scripts/check_ids.py`](scripts/check_ids.py) |
| Web client | Node.js 22, npm (`web/package-lock.json` committed), React, TypeScript 5.9 in strict mode, Vite, Mantine, TanStack Query, React Router, react-pdf (pdf.js) |
| Web client API types | openapi-typescript and openapi-fetch, generated from `web/openapi.json` |
| Web client linting and tests | oxlint, Vitest with Testing Library |
| Web client serving | Caddy (`docker/caddy/Caddyfile`): the static build, and `/api`, `/docs` and `/openapi.json` forwarded to the API |

## Local setup

```sh
uv sync                    # install dependencies
cp .env.example .env       # set the values marked "required", including the bootstrap credentials
docker compose up --build  # start the stack; the API is at http://localhost:8000/api/v1
```

Swagger UI is at `/docs`: use "Authorize" with the bootstrap credentials to call the protected endpoints.

The web client is at <http://localhost:8080> (`WEB_PORT`); log in with the bootstrap credentials.
For development with hot reload, run it with Vite, which forwards `/api`, `/docs` and `/openapi.json` to the API on `localhost:8000`:

```sh
cd web
npm ci
npm run dev                # http://localhost:5173
```

After a change to the API's routes or schemas, update the web client's types in the same pull request:

```sh
uv run python scripts/export_openapi.py web/openapi.json
cd web && npm run generate:api
```

## Checks before pushing

Code:

```sh
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run lint-imports
uv run pytest tests/unit tests/contract
uv run pytest tests/integration      # needs the running stack
uv export --frozen --no-dev --no-emit-project --no-hashes --format requirements-txt | sed 's/+cpu//' | uv run pip-audit --disable-pip --no-deps --strict --ignore-vuln CVE-2026-137940 -r /dev/stdin
```

The last line checks the runtime dependencies in `uv.lock` for known vulnerabilities; the CPU builds of torch are audited as their upstream version, since PyPI does not know `+cpu`.
It needs a POSIX shell (Git Bash on Windows).
The ignored CVE is a temporary exception until Pillow 13.1.0; the reason is in [`dependencies.yml`](.github/workflows/dependencies.yml).

The `SearchIndex` suite runs against the in-memory index and PostgreSQL; its PostgreSQL-only tests check stemming per document language and trigram matching, which the in-memory index does not imitate.
The PostgreSQL variants of the contract tests run only if `INTELLIDOC_TEST_DATABASE_URL` is set, the RustFS variants of the `ObjectStore` suite only if `INTELLIDOC_TEST_S3_ENDPOINT_URL` is set, the RabbitMQ variants of the `JobPublisher` suite only if `INTELLIDOC_TEST_AMQP_URL` is set, the service variants of the `Embedder` suite only if `INTELLIDOC_TEST_EMBEDDING_URL` is set, and those of the `AnswerModel` suite only if `INTELLIDOC_TEST_ANSWER_MODEL_URL` is set (all five always in CI; the embedding and answer model tests in the integration job, which builds their images, so the checks job runs `-m "not embedding_service and not answer_model_service"`).
`docker compose --profile test up -d postgres-test rustfs-test rabbitmq-test embedding-test answer-model-test` starts a throwaway database, object store, broker, embedding service and answer model service for them; their URLs and test credentials are in `.env.example`.
CI runs the answer model service with a small model (`COMPOSE_FILE=compose.yaml:.github/compose.ci.yaml`), so the integration and contract tests there check permissions, sources and the protocol, not answer quality.
The `DocumentParser` contract tests use stub converters; the real Docling and Tesseract run in the integration tests inside the image.

Web client:

```sh
cd web
npm run typecheck && npm run lint && npm test && npm run build
```

CI fails if `web/openapi.json` differs from the API's specification or `web/src/api/schema.d.ts` from `web/openapi.json`.

Documentation:

```sh
python3 scripts/check_ids.py
npx markdownlint-cli2
```

CI runs the same checks: [`docs.yml`](.github/workflows/docs.yml) for documentation, [`code.yml`](.github/workflows/code.yml) for code (including the integration tests against the compose stack), [`codeql.yml`](.github/workflows/codeql.yml) for code scanning, and [`dependencies.yml`](.github/workflows/dependencies.yml) for known vulnerabilities in the Python packages and the images (both also weekly).

## Code conventions

- **Structure:** follow the package layout and the dependency rule above.
- **New infrastructure** goes behind a port in `application`, with an in-memory adapter for unit tests and a contract test suite in `tests/contract/`.
- **Configuration** comes only from environment variables, so the deployment stays portable to an orchestrator; every variable is documented in `.env.example` with its default.
- **Secrets** (signing secret, bootstrap password, the external answer provider's API key) are never committed, logged, stored in the database or returned by the API.
- **Logging:** no passwords, tokens, API keys or document text in logs.
- **API paths:** every route is under `/api/v1` (`API_PREFIX` in `adapters/inbound/http/paths.py`); an incompatible change to the API gets a new prefix. `/openapi.json` and `/docs` stay at the root.
- **Errors:** every error response uses the one JSON error format with code and message (`ErrorResponse` in `adapters/inbound/http/errors.py`); document each error status of a route with `error_responses(...)` so it appears in the OpenAPI specification.
  An operation the Principal's role does not permit returns 403; a repository or document the Principal has no role for returns 404, so its existence is not disclosed.
- **Permission filter:** search and answers get their scope only from the access policy as a `RepositoryScope`; never add a query path without it.
- **Types:** all functions are type-annotated; `Any` and `type: ignore` need a comment with the reason.
- **Web client:** it calls only the public API through the generated types; it hides controls the user's role does not permit, but every permission decision stays in the API. Text from documents and the API is rendered as text, never as HTML (ADR-0013).

## Tests

- A test that verifies an acceptance criterion names it in the form `test_ac_<story>_<criterion>_<description>`, so the criteria can be traced to tests.
- The permission tests for search and answers run in CI for every role and must never be skipped.
- Unit tests use in-memory adapters and need no running services; integration tests may assume the compose stack.

## Documentation conventions

- All documents are in English.
- **Where things go:** requirements and acceptance criteria in [`requirements.md`](docs/requirements.md), scope and plan in [`mvp.md`](docs/mvp.md), the architecture overview in [`architecture.md`](docs/architecture.md), architectural decisions in `docs/adr/`, deployment and operation in [`hosting.md`](docs/hosting.md), the test strategy in [`testing.md`](docs/testing.md), quality measurements in [`evaluation.md`](docs/evaluation.md).
  Each fact is written down in one place; other documents link to it instead of repeating it.
- **IDs** (US, REQ, NFR, AC, C, A, Q, ADR) are stable and never reused; every referenced ID must be defined (`check_ids.py`).
- **Architectural decisions** follow the conventions in `docs/adr/README.md`.
- **Behaviour changes** update the affected requirements, ADRs or docs in the same pull request.
- **AI usage:** significant AI-assisted work on requirements, architecture or code is recorded in [`ai-usage.md`](docs/ai-usage.md) with the prompt, a summary of the result and the team's assessment.

## Branches, commits and pull requests

- `main` holds the state that is handed in or released; `develop` is the integration branch.
- Work happens on short-lived branches from `develop` (e.g. `feature/upload-validation`, `docs/search-requirements`) and is merged into `develop` by pull request; `develop` is merged into `main` by pull request at a milestone.
- Commit messages start with a short summary in the imperative (e.g. "Run docs workflow on pushes to develop"), at most 72 characters.
- A pull request names the stories, requirements or decisions it implements or changes, and is merged only when CI passes.
