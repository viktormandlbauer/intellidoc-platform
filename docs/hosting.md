# Hosting – IntelliDoc Platform

This document describes how the platform is deployed, configured and operated.
The [architecture](architecture.md#3-level-2--containers) explains what each container does, and [`.env.example`](../.env.example) documents every configuration variable.

## 1. Hosting model

The platform runs with Docker Compose on one server that the operating organisation controls.
Documents, vectors and metadata stay on that server ([ADR-0001](adr/0001-use-api-worker-pool-and-postgresql-search.md)).

| Topic | Decision | Source |
|---|---|---|
| Deployment | One host, one [`compose.yaml`](../compose.yaml) | [ADR-0001](adr/0001-use-api-worker-pool-and-postgresql-search.md) |
| Models | Built into the images, so no model download at run time | A-6 |
| Reverse proxy | Caddy, with TLS | [ADR-0016](adr/0016-use-caddy-as-reverse-proxy.md) |
| External language model | Off by default; a Global Admin enables it | [ADR-0010](adr/0010-generate-answers-locally-with-opt-in-external-provider.md), [ADR-0021](adr/0021-allow-the-external-provider-for-extraction-with-a-separate-switch.md) |
| Orchestrator such as Kubernetes | Kept possible, not tested | A-7 |

> **Current limit:** TLS is not implemented yet.
> The web client and the API are served over plain HTTP, so NFR-4 is not met and the stack must not be exposed to an untrusted network.
> [Section 5](#5-network-and-tls) describes safe access until then.

## 2. Services

| Service | Published port | Persistent volume | Notes |
|---|---|---|---|
| `web` | 8080 (`WEB_PORT`) | – | Caddy: web client, and proxy to the API |
| `api` | 8000 (`API_PORT`) | – | HTTP API, Swagger UI and outbox relay |
| `worker` | – | – | Document processing and field extraction; scalable |
| `embedding` | – | – | BAAI/bge-m3 |
| `answer-model` | – | – | Qwen3-4B; optional if only the external provider is used |
| `postgres` | – | `postgres-data` | Metadata, permissions and search index |
| `rustfs` | – | `rustfs-data` | PDF originals |
| `rabbitmq` | – | `rabbitmq-data` | Processing jobs |
| `migrate` | – | – | Runs once per start: migrations, bucket, first Global Admin |

## 3. Server sizing

The figures below come from the ADRs and the configuration.
They are not a measured minimum for the whole stack.

| Component | Memory | Source |
|---|---|---|
| Embedding service | About 2 to 3 GB | [ADR-0014](adr/0014-use-bge-m3-as-embedding-model.md) |
| Answer model | About 3.5 GB (model and context) | [ADR-0015](adr/0015-use-qwen3-4b-instruct-as-local-answer-model.md) |
| Parser process, per worker | Up to 4 GB, then it is stopped | `INTELLIDOC_PARSER_MEMORY_LIMIT_MB` |
| API, PostgreSQL, RustFS, RabbitMQ, Caddy | Not measured | – |

- **Memory:** the three known components can reach about 10.5 GB with one worker. We therefore plan with 16 GB as a starting point and up to 4 GB for each further worker. Load tests must confirm this.
- **CPU:** OCR, embedding and answer generation share the CPU. More cores shorten all three. No GPU is required.
- **Disk:** the app, embedding and answer model images take about 3 GB each. Originals, the index and the build cache come on top.
- **Limits:** `compose.yaml` sets no memory limits for the containers. On a shared server, add them in a Compose override.

Record the hardware used for measurements in the [evaluation](evaluation.md#5-results).

### Costs

All services and models are free to self-host ([`mvp.md` §6](mvp.md#6-dependencies-and-costs)).
Costs arise for the server and, if enabled, for the external provider, which charges per token.
The target server and its budget are not decided yet.

## 4. Installation

Requirements: Docker with Compose, Git, and internet access while the images are built.

1. Clone the repository and create the configuration.

   ```sh
   cp .env.example .env
   ```

2. Set every value marked "Required" in `.env`: the PostgreSQL, RustFS and RabbitMQ credentials, `INTELLIDOC_JWT_SECRET`, and the username and password of the first Global Admin.

3. Build and start the stack. The first build downloads several gigabytes of models.

   ```sh
   docker compose up --build --detach --wait
   ```

4. Check that the API and the database respond.

   ```sh
   curl http://localhost:8000/api/v1/health
   ```

5. Open <http://localhost:8080>, log in as the Global Admin and create users and repositories.

After the first start, the bootstrap password can be removed from `.env`.
The migration job changes nothing while an active Global Admin exists.

## 5. Network and TLS

By default, Docker publishes ports 8000 and 8080 on all network interfaces, and these rules can bypass host firewalls such as `ufw`.
Until TLS is available, bind both ports to the server itself in `.env`:

```sh
API_PORT=127.0.0.1:8000
WEB_PORT=127.0.0.1:8080
```

Remote users then connect through an SSH tunnel or a VPN, for example:

```sh
ssh -L 8080:localhost:8080 user@server
```

The target setup in [ADR-0016](adr/0016-use-caddy-as-reverse-proxy.md) publishes only port 443 on Caddy and removes the API's own port.
Certificates come from the operator, or from Caddy's internal certificate authority for the demo.

**Outbound traffic:** none is needed at run time in the default configuration.
Only the API and the worker need outbound HTTPS, and only while an external provider is enabled.

## 6. Configuration and secrets

- All configuration comes from environment variables. Compose reads them from `.env`, which Git ignores.
- Limit read access to `.env` to the operator. It contains all credentials in clear text.
- Changing `INTELLIDOC_JWT_SECRET` logs out every user.
- The PostgreSQL, RustFS and RabbitMQ credentials are stored in their volumes on first start. Changing them later in `.env` alone breaks the connection.
- An external provider needs both the connection in `.env` and the switch of a Global Admin. Check its data processing terms and location first.

### Search and answer settings

These settings control [passage retrieval and citations](architecture.md#45-passage-retrieval-and-citations).

| Setting | Default | Effect |
|---|---|---|
| `INTELLIDOC_ANSWER_CANDIDATES` | 40 | Maximum hybrid candidates before relevance filtering |
| `INTELLIDOC_ANSWER_MAX_PASSAGES` | 5 | Maximum passages in the prompt, including neighboring context |
| `INTELLIDOC_RERANKER_ENABLED` | false | Set to `true` and rebuild the app image to bundle [BGE reranker v2 M3](https://huggingface.co/BAAI/bge-reranker-v2-m3). The API loads the model on first use and falls back to hybrid order when busy or unavailable. |
| `INTELLIDOC_PASSAGE_SUMMARY` | false | Add one local model summary per PDF to the embedding context during processing. |
| `INTELLIDOC_CITATION_REVIEW` | true | For local answers, request a second local assessment with a 20-second timeout. The UI flags negative or unconfirmed citations. |

## 7. Operation

| Task | Command |
|---|---|
| Show the state of all services | `docker compose ps` |
| Follow the logs | `docker compose logs --follow api worker` |
| Run three workers | `docker compose up --detach --scale worker=3` |
| Run without the local answer model | `docker compose up --detach --scale answer-model=0` |
| Stop the stack and keep the data | `docker compose down` |

`docker compose down --volumes` deletes all documents and metadata permanently.

Without the local answer model, also set `INTELLIDOC_ANSWER_MODEL_URL=` (empty) in `.env`.
Answers and extraction then need the external provider.

### What happens when a service fails

| Failed service | Effect |
|---|---|
| `worker` | New documents wait. Login, search, answers and downloads continue. |
| `embedding` | Search and answers use keywords and exact terms only. Documents processed meanwhile become `failed`. |
| `answer-model` | Answers return 503. Search continues. Field extraction fails and can be restarted. |
| `rabbitmq` | Uploads are accepted. Their jobs are sent once the broker is back. |
| `rustfs` | Uploads, downloads and processing fail. Search continues. |
| `postgres` | The platform is unavailable. |

A failed document cannot be restarted yet (US-10); upload it again after the cause is fixed.
Compose restarts crashed services automatically.
There is no monitoring or alerting beyond the container health checks and logs.

## 8. Backup and restore

PostgreSQL and RustFS belong together: the database refers to originals in the object store.
RabbitMQ holds jobs that are not processed yet.
The simplest consistent backup therefore stops the stack and saves all three volumes.

> This procedure has not been rehearsed yet. Test a restore on a separate machine before relying on it.

Run the commands in a POSIX shell in the repository root:

```sh
mkdir -p backup
docker compose stop
for volume in postgres-data rustfs-data rabbitmq-data; do
  docker run --rm -v "intellidoc_$volume:/data:ro" -v "$PWD/backup:/backup" \
    alpine tar czf "/backup/$volume.tar.gz" -C /data .
done
docker compose up --detach --wait
```

Store the archives and a copy of `.env` on another machine, encrypted.

To restore on a machine without existing data, check out the same version, copy `.env` and the archives there, and run:

```sh
docker compose create --build
for volume in postgres-data rustfs-data rabbitmq-data; do
  docker run --rm -v "intellidoc_$volume:/data" -v "$PWD/backup:/backup:ro" \
    alpine tar xzf "/backup/$volume.tar.gz" -C /data
done
docker compose up --detach --wait
```

## 9. Updates

1. Create a backup.
2. Check out the new version and compare `.env` with the new `.env.example`.
3. Run `docker compose up --build --detach --wait`. The migration job updates the database before the API and the workers start.
4. Check the health endpoint, one search and one answer.

To go back to an older version, restore the backup.
Some updates need existing documents to be refreshed, as described below.

### Refreshing existing documents

**Passages:** Migration `0011` preserves existing rows. They keep their old vectors and page assignments until refreshed.
After rebuilding the stack and applying migrations, run the following command with one or more document UUIDs.

```sh
docker compose run --rm worker python -m intellidoc_platform.bootstrap.worker --refresh-passages DOCUMENT_ID
```

The worker parses the original PDF and swaps the text passages in one transaction after successful embedding.
This changes passage IDs. The command skips inactive documents, current indexes, and documents with individually saved passages.
With passage summaries enabled, the command also upgrades page-aware passages that lack summaries. If summary generation fails, the refresh keeps the previous passages and can be retried. The command returns a nonzero exit code for skips or failures. Extracted fields and document status are preserved.

**Field vectors:** existing field vectors may include the template name and labels. Restart extraction to refresh those vectors with values alone.
This re-runs the configured extraction model and preserves manual corrections.

## 10. Open points

| Point | Needed for |
|---|---|
| TLS in Caddy and removal of the API's published port | NFR-4 |
| Target server, its budget and the origin of its certificate | Demo and operation |
| Measured resource use of the complete stack | Sizing, NFR-1, NFR-2, NFR-9 |
| Rehearsed restore | Operation |
