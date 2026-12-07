---
status: proposed
date: 2026-12-07
---

# Build the web client as a React, TypeScript and Vite single-page app

## Context and Problem Statement

The MVP has no graphical user interface: Swagger UI serves as the demo client, and scripts and other teams' systems use the API directly (`mvp.md` §3 and §5).
Swagger UI shows single endpoints, not the workflows of the four roles: uploading a PDF and following its processing status, searching and opening a hit at its page, asking a question and following its sources, and managing users, repositories and members.
If the team adds a web client, it needs a technology and a way to connect it to the API that keep the existing decisions intact: one HTTP API published as OpenAPI ([ADR-0002](0002-use-python-and-fastapi-with-ports-and-adapters.md)), bearer-token authentication ([ADR-0004](0004-authenticate-with-signed-jwt-and-per-request-user-check.md)) and permission checks on the server only ([ADR-0005](0005-filter-search-by-repository-at-query-time.md)).
Which technology should the web client use, and how is it connected to the API?

## Decision Drivers

* The API stays the only interface and the only place where permissions are decided; the client adds no access path that bypasses the access policy or the search permission filter (REQ-ACL-1…6).
* The client follows the API contract published as OpenAPI 3 (NFR-8) and notices when the contract changes.
* Authentication uses the existing tokens: login returns a token with a lifetime of 60 minutes and no refresh (REQ-AUT-1, ADR-0004); every other request without valid authentication gets 401 (REQ-AUT-2).
* The main workflows are supported: upload of PDFs up to 50 MB (REQ-DOC-1), processing status that changes in the background (REQ-ING-2), paginated search hits with page and excerpt (REQ-SRCH-3), download (REQ-DOC-5), answers with page-level sources that may take up to 60 s (REQ-ANS-1, NFR-9), and the administration of US-1…US-4.
* No passwords or tokens in logs and only TLS for external traffic (NFR-4); the client does not weaken this.
* The client keeps no state on the server and is deployed as one more container or static files behind the reverse proxy ([ADR-0016](0016-use-caddy-as-reverse-proxy.md), A-7).
* Small team, one semester: a mainstream toolchain with good documentation, and no change to the Python code base or its structure.

## Considered Options

* React with TypeScript and Vite, as a static single-page app
* Svelte with TypeScript (SvelteKit in static mode), as a static single-page app
* Server-rendered HTML with Jinja2 and HTMX inside the API
* Python UI framework (Streamlit or NiceGUI) as a separate client of the API
* No web client; keep Swagger UI as the only interactive client

## Decision Outcome

Chosen option: "React with TypeScript and Vite, as a static single-page app", because it is a pure client of the existing API, so authentication, permissions and the Python structure stay unchanged, it can use a client generated from the OpenAPI specification, and it is the most widely known option for building the role-specific workflows in one semester.

* **Location and build:** the client lives in `web/` in this repository.
  A multi-stage Docker build runs `npm ci` and `vite build` and produces static files; no Node.js process runs in production.
* **Serving:** the Caddy reverse proxy ([ADR-0016](0016-use-caddy-as-reverse-proxy.md)) serves the static files at `/` and forwards `/api/v1`, `/openapi.json` and `/docs` to the API.
  Client and API share one origin, so the API needs no CORS configuration and the TLS setup stays in one place (NFR-4).
  In development, the Vite dev server forwards `/api` to the API on `localhost`.
* **API client:** TypeScript types are generated from `/openapi.json` with `openapi-typescript`; requests go through `openapi-fetch`.
  The generated file is committed, so a change to the API contract shows up as a diff and as type errors in the client.
* **Server state:** TanStack Query caches responses and polls the processing status of documents in `pending` or `processing` until it is `indexed` or `failed`.
* **Authentication:** the client sends the token as a bearer header.
  It keeps the token in `sessionStorage`, so a reload does not log the user out and closing the tab does.
  On any 401, which includes expiry and deactivation (AC-2.3), the client discards the token and shows the login page.
* **Roles in the UI:** the client hides actions the user's role does not permit, for convenience only; the API's 403 and 404 responses remain the decision.
* **PDF display and download:** because the download endpoint needs the bearer header, the client fetches the original with the header and opens it in pdf.js (`react-pdf`) at the page of the hit or source, or offers it as a file.
* **Rendering of document text:** excerpts, answers and file names are rendered as text, never as HTML, and a Content Security Policy from the reverse proxy forbids inline scripts, because a token in `sessionStorage` is readable by injected scripts.

### Consequences

* Good, because the client uses only the public API, like every other client; permissions, the search permission filter and ADR-0004 need no change.
* Good, because the Python package, its import contracts and its tests are not touched.
* Good, because type generation from OpenAPI makes contract changes visible at build time instead of at runtime.
* Good, because static files keep no server-side state and scale without coordination (A-7).
* Good, because React has the largest ecosystem for the needed parts (data fetching, forms, PDF display) and is the most likely to be known by team members.
* Neutral, because answers are shown only when complete; streaming would need a change to the answer endpoint and is not planned.
* Bad, because a second language and toolchain (TypeScript, Node.js, npm) are added, which ADR-0002 avoided for the back end; CI, CodeQL scanning (`codeql.yml`), dependency updates and onboarding grow.
* Bad, because a token in `sessionStorage` can be stolen by a cross-site scripting flaw; this is mitigated by rendering untrusted text as text and by the Content Security Policy, not removed.
* Bad, because `mvp.md` §5 excludes a graphical interface; the scope must be changed before work on the client starts.

### Confirmation

* A CI job in `code.yml` (or its own workflow) runs `npm ci`, type checking (`tsc -b`), linting (oxlint, the linter of Vite's template), unit tests and `vite build` for `web/`.
* The same job exports the OpenAPI specification from the application, regenerates the TypeScript types and fails if they differ from the committed file.
* A smoke test with Playwright against the Compose stack covers login, upload until `indexed`, search, opening a hit at its page, and logout after a 401.
* Code review checks that the client renders no API text as HTML and that no permission decision exists only in the client.

## Pros and Cons of the Options

### React with TypeScript and Vite

* Good, because it consumes the API unchanged and can use types generated from OpenAPI.
* Good, because it has the largest ecosystem and the most learning material.
* Good, because Vite builds static files quickly and needs little configuration.
* Bad, because React leaves routing, data fetching and forms to libraries the team must choose and learn.
* Bad, because it adds Node.js and npm to the toolchain.

### Svelte with TypeScript (SvelteKit in static mode)

* Good, because it consumes the API unchanged, like React.
* Good, because components need less code than in React.
* Neutral, because SvelteKit's server features are unused in static mode.
* Bad, because the ecosystem and the number of developers who know it are smaller.
* Bad, because it adds Node.js and npm to the toolchain, like React.

### Server-rendered HTML with Jinja2 and HTMX inside the API

* Good, because it keeps one language and one toolchain, as in ADR-0002.
* Good, because no build step and no client-side state are needed.
* Bad, because browsers do not send bearer headers on navigation, so it needs cookie authentication with CSRF protection next to the bearer tokens of ADR-0004.
* Bad, because it adds a second inbound adapter that returns HTML, which grows the API container and its tests and mixes presentation into the back end.
* Bad, because interactive parts such as the PDF view at a page and status polling still need JavaScript.

### Python UI framework (Streamlit or NiceGUI) as a separate client

* Good, because it keeps Python as the only language and is fast for a search and question demo.
* Bad, because these frameworks keep a server-side session per user, which is state outside the data stores (A-7).
* Bad, because forms and tables for users, repositories and members, and the PDF view at a page, are harder to build than in a general front-end framework.
* Bad, because there is no typed client from OpenAPI; the contract is checked only at runtime.

### No web client; keep Swagger UI

* Good, because it costs nothing and matches the current scope (`mvp.md` §5).
* Bad, because it shows single endpoints instead of workflows, needs the user to copy IDs between calls, and does not show a PDF at the page of a hit.

## More Information

* Next.js or another React framework with a Node.js server was not considered, because the client needs no server rendering, and a server process would add a container with its own runtime.
* When this ADR is accepted, `mvp.md` (scope, §5) and the system context and container diagrams in `architecture.md` are updated: users reach the system through the web client, Swagger UI or scripts, and the reverse proxy also serves the client's static files.
* The choice of UI component library and the folder layout of `web/` are conventions for [`CONTRIBUTING.md`](../../CONTRIBUTING.md), not part of this decision.
* Revisit if the answer endpoint starts streaming, or if OIDC (`mvp.md` §5) replaces local login, because both change how the client authenticates and receives answers.
