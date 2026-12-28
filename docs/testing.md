# Testing – IntelliDoc Platform

This document describes what is tested, at which level, and what is not covered yet.
[`CONTRIBUTING.md`](../CONTRIBUTING.md#checks-before-pushing) lists the commands for running every check locally.
Search and answer quality is measured separately; see the [evaluation](evaluation.md).

## 1. Goals

1. **No leaks:** nobody finds, downloads or gets answers from documents they may not read (US-8, US-13).
2. **Traceable requirements:** every Must acceptance criterion maps to a test.
3. **Replaceable infrastructure:** in-memory and real adapters behave the same.
4. **Robust processing:** a crash loses no document, and every failure ends in a visible status.

## 2. Test levels

| Level | Location | What it checks | Needs |
|---|---|---|---|
| Static checks | – | Formatting and linting (ruff), types (mypy strict), dependency rule (import-linter) | – |
| Unit | `tests/unit/` | Domain rules and use cases, mostly through the HTTP API with in-memory adapters | – |
| Contract | `tests/contract/` | One suite per port, run against the in-memory and the real adapter; database migrations | PostgreSQL, RustFS, RabbitMQ and the model services for the real adapters |
| Integration | `tests/integration/` | The running Compose stack with real OCR, embedding and answer generation | Full stack |
| Web client | `web/src/**/*.test.ts(x)` | Filters, citations, streaming, permissions and pages (Vitest, Testing Library) | Node.js |
| Security scans | `.github/workflows/` | CodeQL, pip-audit, and Trivy for the app and embedding images | CI |
| Documentation | `.github/workflows/docs.yml` | Markdown style, internal links, defined requirement IDs | – |
| Manual demo | [`mvp.md` §2](mvp.md#2-demo-scenario-the-complete-use-case) | The complete use case with all roles | Full stack |

Most tests are unit tests, because they are fast and need no services.
Contract tests justify this: they show that the in-memory adapters used there match the real ones.

## 3. Traceability

A test for an acceptance criterion carries its ID in the name: `test_ac_<story>_<criterion>_<description>`.
To find the tests for AC-8.2:

```sh
git grep "test_ac_8_2" tests
```

| Story | Criteria | Unit or contract | Integration |
|---|---|---|---|
| US-1 Bootstrap | AC-1.1 to AC-1.3 | Yes | Yes |
| US-2 Users | AC-2.1 to AC-2.4 | Yes | AC-2.1 to AC-2.3 |
| US-3 Repositories | AC-3.1 to AC-3.3 | Yes | AC-3.2, demo steps |
| US-4 Membership | AC-4.1 to AC-4.5 | Yes | AC-4.2, demo steps |
| US-5 Upload | AC-5.1 to AC-5.5 | AC-5.1 to AC-5.4 | AC-5.3 to AC-5.5, demo steps |
| US-6 List and download | AC-6.1 to AC-6.3 | Yes | Demo steps |
| US-7 Search | AC-7.1 to AC-7.7 | Yes; AC-7.2 is a placeholder | AC-7.1, AC-7.3, AC-7.5, AC-7.6 |
| US-8 Permission-safe search | AC-8.1 to AC-8.4 | Yes | AC-8.2 to AC-8.4; AC-8.1 within the role tests |
| US-9 Deactivation | AC-9.1 to AC-9.4 | Yes | AC-9.1, AC-9.2, demo steps |
| US-13 Answers | AC-13.1 to AC-13.7 | Yes | AC-13.1 to AC-13.5, AC-13.7 |

AC-13.6 requires that the permission tests for answers run in CI, which the pipeline fulfils.
AC-7.2, AC-13.1 and AC-13.7 refer to the evaluation set.
Until it exists, their tests use fixed sample texts and prove the mechanism, not the quality.

## 4. Focus areas

### Permissions

- Search and answer tests run for every role, including a user without any role, and check hits, hit counts and sources.
- A recording answer model proves that no forbidden passage was sent to the model (AC-13.3).
- Revoking a role takes effect with the next request (AC-8.2, AC-13.4).
- These tests must never be skipped.

### Failures

| Simulated failure | Expected result |
|---|---|
| Worker killed during processing | Document reaches `indexed` or `failed` (NFR-7) |
| API killed before the job is sent | Document is processed after the restart |
| Embedding service stopped | Search and answers continue with exact terms and stay permission-safe |
| Answer model stopped | Answers return 503, search continues |
| Parser hangs or uses too much memory | Document becomes `failed`, the worker continues |

### Security

Tests cover salted Argon2id hashes, expired and tampered tokens, protected routes, the JSON error format, and logs without passwords or tokens (NFR-4, NFR-8).

### AI components

Generated text varies, so automated tests never compare the wording of an answer.
They check the sources, the permissions, the "no answer" rule and the protocol.
CI uses the smaller Qwen2.5-1.5B to save time and memory, so a green pipeline says nothing about answer quality.

## 5. Continuous integration

Every pull request and every push to `main` or `develop` runs these workflows:

| Workflow | Content |
|---|---|
| [`code.yml`](../.github/workflows/code.yml) | Static checks, unit, contract, web and integration tests |
| [`dependencies.yml`](../.github/workflows/dependencies.yml) | Known vulnerabilities; also weekly |
| [`codeql.yml`](../.github/workflows/codeql.yml) | Code scanning; also weekly |
| [`docs.yml`](../.github/workflows/docs.yml) | Documentation checks |

Locally, contract tests skip an adapter whose service is not configured.
In CI, a missing service is an error, so a real adapter cannot go untested unnoticed.

### Latest result

CI run on `develop`, commit `6cfeb2d`, 21 December 2026:

| Suite | Passed | Skipped | Duration |
|---|---|---|---|
| Unit and contract | 1,083 | 4 | 1 min 49 s |
| Contract, embedding and answer model services | 15 | 0 | 48 s |
| Integration | 60 | 0 | 8 min 27 s |
| Web client | 75 | 0 | – |

The four skipped tests check PostgreSQL's language matching, which the in-memory index deliberately does not imitate.
They ran and passed against PostgreSQL.
Parameterised tests count once per case.

## 6. Known gaps

| Gap | Affects | Next step |
|---|---|---|
| No evaluation set | NFR-3, AC-7.2, AC-13.1, AC-13.7 | Build it, see [evaluation](evaluation.md) |
| No load test or timed runs | NFR-1, NFR-2, NFR-9 | Write the scripts and measure on the target server |
| No extraction evaluation set | NFR-10 | Collect at least 20 invoices with expected values |
| No TLS, so no test that plain HTTP is refused | NFR-4 | Implement and test together with [ADR-0016](adr/0016-use-caddy-as-reverse-proxy.md) |
| No automated browser test of the whole web client | Demo | Run the demo scenario by hand before each release |
| No measured code coverage | – | Decide whether a target is useful |
| CVE-2026-137940 (Pillow) is ignored in the dependency audit, because no fixed release exists | Security | Update to Pillow 13.1.0 and remove the exception from `dependencies.yml` |
| Answer model and web images and npm packages are not scanned for vulnerabilities in CI | Security | Add them to `dependencies.yml` |
