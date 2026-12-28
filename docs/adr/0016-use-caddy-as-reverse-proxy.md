---
status: proposed
date: 2026-12-07
---

# Use Caddy as the reverse proxy

## Context and Problem Statement

All external traffic must use TLS (NFR-4).
Assumption A-4 placed a reverse proxy in front of the API to terminate TLS and left the product open until the deployment setup ([`architecture.md`](../architecture.md) §1.3); Compose plans it for phase 6 (`mvp.md` §7).
The proxy also has to enforce a body size limit slightly above the API's upload limit ([ADR-0012](0012-validate-uploads-before-storing-original-and-metadata.md)), pass long answer requests through (NFR-9), and, if the web client of [ADR-0013](0013-build-web-client-with-react-typescript-and-vite.md) is built, serve its static files on the same origin as the API.
Which product is the reverse proxy?

## Decision Drivers

* TLS for all external traffic, and plain HTTP refused (NFR-4).
* Certificates for a company server whose host name may not be reachable from the internet.
* Uploads up to 50 MB (REQ-DOC-1) are streamed to the API, which writes them to its own temporary file (ADR-0012); the proxy's body size limit lies above the API's, so the API answers 413 in the JSON error format.
* Answer requests may take up to 60 s at P95 (NFR-9) and the API waits up to 90 s for the answer model (`INTELLIDOC_ANSWER_TIMEOUT_SECONDS`); downloads are streamed (REQ-DOC-5).
* No passwords, tokens or API keys in logs (NFR-4), also not in the proxy's access log.
* Static files of the web client at `/` with a fallback to `index.html`, and a Content Security Policy for them (ADR-0013).
* Self-hosted, free, permissive licence (`mvp.md` §6); configuration from the environment and as little local state as possible (A-7).
* Small team: one short configuration file that every member can read.

## Considered Options

* Caddy
* nginx
* Traefik

## Decision Outcome

Chosen option: "Caddy", because it is the only option that terminates TLS with managed certificates, serves the web client's static files and forwards to the API from one short configuration, and its defaults already fit the API: request bodies are streamed, responses have no timeout, and credentials are redacted in its logs.

* **Service:** the Compose service `web` (`docker/web.Dockerfile` on the official `caddy` image, Caddyfile in `docker/caddy/`), which already serves the web client and forwards to the API over plain HTTP, becomes the reverse proxy; the site address and the certificate paths come from the environment.
  Only the proxy publishes a port to the host (443); the API, Swagger UI and the other services are reachable only through the proxy or the Compose network.
  Publishing the API's port 8000 for local development moves to a Compose override file.
* **TLS:** the operator supplies a certificate and key for the server's host name, mounted read-only.
  For local use and the demo, Caddy's internal certificate authority (`tls internal`) issues the certificate; ACME is used only if the host name is publicly reachable.
* **Plain HTTP:** port 80 is not published and Caddy's HTTP-to-HTTPS redirect is disabled, so plain HTTP is refused rather than redirected; a redirect would still accept the first request, including its bearer token, in clear text.
* **Routing:** `/api/*`, `/openapi.json` and `/docs` go to the API with `reverse_proxy`; everything else is served from the web client's build with `file_server` and `try_files {path} /index.html`.
  The API runs uvicorn with proxy headers enabled and trusts only the proxy's address, so client addresses and the scheme are correct in logs and in the OpenAPI specification.
* **Limits:** `request_body` `max_size` comes from the environment, by default 51 MiB, and must stay above the API's limit (`INTELLIDOC_MAX_UPLOAD_BYTES`) plus its 64 KiB allowance for multipart framing; request bodies are not buffered, and responses have no proxy timeout, so the API's own timeouts apply.
* **Headers:** the Content Security Policy of ADR-0013 and `Strict-Transport-Security` are set for the web client's paths; `/docs` keeps a policy that allows Swagger UI's scripts.
* **Logs:** JSON access logs to stdout; Caddy's default redaction of `Authorization` and `Cookie` headers stays on, and request bodies are never logged.

### Consequences

* Good, because certificates are issued and renewed by Caddy, or loaded from files, without a separate tool such as certbot.
* Good, because uploads are streamed to the API and written to disk only once, in the API's temporary file (ADR-0012).
* Good, because long answer requests and streamed downloads are not cut off by a proxy timeout.
* Good, because one container serves the web client and forwards to the API, so ADR-0013 needs no extra web server.
* Good, because the Caddyfile for this setup is about 30 lines and readable without knowledge of Caddy.
* Neutral, because Caddy is Apache-2.0 licensed and ships as an official image, like the other services.
* Bad, because the internal certificate authority keeps its keys in Caddy's data volume; this is local state outside the data stores (A-7), and every client must trust its root certificate.
  With operator-supplied certificates, the volume is not needed.
* Bad, because the team has less experience with Caddy than with nginx, and fewer operations guides exist for it in company environments.

### Confirmation

* An integration test against the Compose stack checks that a request over HTTPS reaches the API, that a plain HTTP connection to the published ports fails (NFR-4), and that an upload of exactly the API's limit passes the proxy while a larger one gets 413 in the API's JSON error format (ADR-0012).
* An integration test checks that an answer request taking longer than 60 s is not cut off by the proxy.
* A log-capture test of the proxy's access log checks that no `Authorization` header value appears after a login and an authenticated request.
* `caddy validate` runs on the Caddyfile in CI.

## Pros and Cons of the Options

### Caddy

* Good, because it has automatic HTTPS, an internal certificate authority and certificate files as options, with secure TLS defaults.
* Good, because it streams request bodies and sets no response timeout by default.
* Good, because it redacts credentials in access logs by default.
* Good, because it serves static files with a fallback for a single-page app.
* Bad, because it is less widely known than nginx.
* Bad, because the internal certificate authority needs a persistent volume.

### nginx

* Good, because it is the most widely used reverse proxy, with mature documentation and long operational experience.
* Good, because it is BSD-licensed and has a small resource footprint.
* Bad, because certificates must be obtained and renewed by a separate tool or by hand.
* Bad, because its defaults do not fit the API: a body limit of 1 MB, a read timeout of 60 s that is shorter than the answer timeout, and buffering of request bodies to disk, which writes each upload twice; all three must be changed and kept in sync.
* Bad, because the configuration is longer and easier to get wrong (TLS settings, headers per location).

### Traefik

* Good, because it obtains certificates by ACME and discovers services from Docker labels.
* Good, because it is MIT-licensed and has a dashboard and metrics.
* Bad, because it cannot serve static files, so the web client of ADR-0013 needs another web server container.
* Bad, because discovery from Docker labels needs access to the Docker socket, which gives the proxy control over the host; the file provider avoids that but removes the main advantage.
* Bad, because its routing model for many dynamic services is more than this deployment with one API needs.

## More Information

* Phase 6 (`mvp.md` §7) adds TLS, refuses plain HTTP and removes the API's published port; until then the `web` service and the API are published over plain HTTP for local use and the demo only.
* Revisit if the deployment moves to an orchestrator such as Kubernetes (A-7), where an ingress controller may take over TLS termination; the Caddyfile's routing then moves to the ingress or Caddy runs behind it.
