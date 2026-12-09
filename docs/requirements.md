# Requirements – IntelliDoc Platform

See the [MVP](mvp.md) for scope and the [architecture](architecture.md) for design decisions.

## 1. Conventions

**Priority (MoSCoW):** tags used for user stories and requirements.

| Tag | Meaning |
|---|---|
| **M** – Must | Indispensable for the MVP demo scenario. Without it the core use case does not work or is insecure. |
| **S** – Should | Planned for this semester after all Musts are done. MVP is demonstrable without it. |
| **C** – Could | Only if time remains. Specified at story level only. |
| **W** – Won't (this semester) | Explicitly out of scope; listed with reasons in `mvp.md`, section 5. |

**Wording:** "The API" = the HTTP interface. "The system" = API plus processing worker and search index. Requirement IDs are stable (removed IDs are not reused); each requirement references the user story it serves.

The [demo scenario](mvp.md#2-demo-scenario-the-complete-use-case) exercises upload, search, sourced answers and access revocation.

## 2. Roles

| Role | Scope | Permissions |
|---|---|---|
| Global Admin | System | Manages users, repositories, system-wide settings (external answer provider) and global extraction templates; has all Repo Admin permissions in every active repository without holding a repository role. |
| Repo Admin | One repository | Manages members of the repository; all Contributor permissions; deactivates any document; sees and retries failed processing; manages the repository's extraction templates and default template. |
| Contributor | One repository | All Reader permissions; uploads documents; deactivates own documents; chooses the extraction template of own documents and corrects their extracted values. |
| Reader | One repository | Lists, searches and downloads documents of the repository and reads their extracted values. |

Repository roles are hierarchical (Reader ⊂ Contributor ⊂ Repo Admin). A user holds at most one role per repository.

## 3. User stories

### 3.1 Overview

| ID | Priority | Summary |
|---|---|---|
| US-1 | M | Bootstrap the first Global Admin |
| US-2 | M | Manage users |
| US-3 | M | Create repositories and appoint Repo Admins |
| US-4 | M | Manage repository membership |
| US-5 | M | Upload PDFs and see processing status |
| US-6 | M | List and download documents |
| US-7 | M | Search by natural language or exact term |
| US-8 | M | Permission-safe search |
| US-9 | M | Deactivate documents |
| US-10 | S | See and retry failed processing |
| US-11 | S | Deactivate repositories |
| US-12 | S | API keys for integrations |
| US-13 | M | Generated answers with sources |
| US-16 | S | Enable an external answer provider |
| US-17 | S | Narrow search with filters |
| US-18 | S | Ask questions about a saved context |
| US-19 | S | See passages and a question on a map of meaning |
| US-20 | S | Manage extraction templates |
| US-21 | S | Extract template fields from documents |
| US-22 | S | Correct extracted values |
| US-23 | S | Search by extracted fields |
| US-24 | S | Follow-up questions and streamed answers |
| US-25 | S | Enable an external provider for extraction |

### 3.2 Test data

All acceptance criteria start from the following base state, unless their **Given** clause says otherwise. Each criterion is independent; changes made by one criterion do not carry over to the next.

| Name | Definition |
|---|---|
| **R1** | Active repository named "Legal". |
| **R2** | Active repository named "HR". |
| **admin** | Global Admin; holds no repository role. |
| **alice** | Repo Admin of R1. |
| **bob** | Contributor in R1. |
| **carol** | Reader in R1. |
| **dave** | Reader in R2 only. |
| **erin** | Active user without any repository role. |
| **frank** | Does not exist yet (created in AC-2.1). |
| **D1** | Active document in R1, uploaded by bob, status `indexed`, containing the term "Rahmenvertrag 2024-117". |

### 3.3 Must stories

#### US-1 – Bootstrap `M`

> As the **operator**, I want to create the first Global Admin at installation time, so that the system can be administered without self-registration.

**Requirements:** REQ-USR-1

| ID | Acceptance criterion |
|---|---|
| AC-1.1 | **Given** an empty database and configured bootstrap credentials, **when** the system starts (or the bootstrap CLI command runs), **then** exactly one active Global Admin with those credentials exists. |
| AC-1.2 | **Given** a Global Admin already exists, **when** the bootstrap runs again, **then** no further user is created and existing credentials are unchanged. |
| AC-1.3 | **When** a create-user request is sent without a token, **then** the API responds 401. |

#### US-2 – Manage users `M`

> As a **Global Admin**, I want to create, edit and deactivate users, so that only known people can access documents.

**Requirements:** REQ-USR-2, REQ-USR-3, REQ-USR-4, REQ-AUT-1, REQ-AUT-2

| ID | Acceptance criterion |
|---|---|
| AC-2.1 | **When** admin creates user "frank", **then** frank can log in and receives a token. |
| AC-2.2 | **When** carol calls the create-user endpoint, **then** the API responds 403. |
| AC-2.3 | **Given** bob holds a valid token, **when** admin deactivates bob, **then** bob's next request with that token returns 401, a new login returns 401, and D1 remains listed with bob as uploader. |
| AC-2.4 | **When** admin attempts to deactivate the last active Global Admin, **then** the API responds 409 and nothing changes. |

#### US-3 – Repositories `M`

> As a **Global Admin**, I want to create repositories and appoint Repo Admins, so that each team manages its own documents.

**Requirements:** REQ-REP-1, REQ-REP-2, REQ-ACL-1, REQ-ACL-4

| ID | Acceptance criterion |
|---|---|
| AC-3.1 | **When** admin creates repository "Finance", **then** it gets a system-generated ID and appears in admin's repository list. |
| AC-3.2 | **When** admin creates a repository "legal" (R1 is named "Legal"), **then** the API responds 409. |
| AC-3.3 | **When** admin appoints erin as Repo Admin of R1, **then** erin can grant roles in R1 and receives 404 when granting roles in R2 (no role there, REQ-ACL-3). |

#### US-4 – Membership `M`

> As a **Repo Admin**, I want to grant, change and revoke roles in my repository, so that I control who may read or upload.

**Requirements:** REQ-REP-2, REQ-REP-3, REQ-ACL-2, REQ-ACL-3

| ID | Acceptance criterion |
|---|---|
| AC-4.1 | **When** alice grants erin the Reader role in R1, **then** erin sees R1 in her repository list and can list its documents. |
| AC-4.2 | **When** carol tries to upload to R1, **then** the API responds 403. |
| AC-4.3 | **When** alice changes carol's role in R1 from Reader to Contributor, **then** carol can upload to R1 with her next request. |
| AC-4.4 | **When** alice lists the members of R1, **then** each member is shown with exactly one role. |
| AC-4.5 | **When** dave requests any resource of R1 (repository, document, members), **then** the API responds 404 (existence is not disclosed). |

#### US-5 – Upload and status `M`

> As a **Contributor**, I want to upload PDFs (also scanned ones) and see their processing status, so that I know when they are searchable.

**Requirements:** REQ-DOC-1, REQ-DOC-2, REQ-DOC-3, REQ-DOC-8, REQ-ING-1, REQ-ING-2, REQ-ING-3, REQ-ING-4

| ID | Acceptance criterion |
|---|---|
| AC-5.1 | **When** bob uploads a valid PDF to R1, **then** the API responds 201 with document ID, status `pending`, name, size, SHA-256 checksum, uploader and upload timestamp. |
| AC-5.2 | **When** bob uploads a text file renamed to `.pdf` with MIME type `application/pdf`, **then** the API responds 415 and no document is created. |
| AC-5.3 | **When** bob uploads a PDF larger than the configured limit (default 50 MB), **then** the API responds 413. |
| AC-5.4 | **Given** bob uploaded a valid PDF, **when** processing completes, **then** its status has passed through `processing` and is `indexed`. |
| AC-5.5 | **Given** a scanned PDF without a text layer was uploaded, **when** processing completes, **then** a search for a word printed on its first page returns it (OCR). |

#### US-6 – List and download `M`

> As a **Reader**, I want to list and download the documents of my repositories, so that I can work with the originals.

**Requirements:** REQ-DOC-4, REQ-DOC-5

| ID | Acceptance criterion |
|---|---|
| AC-6.1 | **When** carol lists R1, **then** she receives all active documents of R1 with name, size, uploader, upload timestamp and status, paginated (default 50 per page). |
| AC-6.2 | **When** carol downloads D1, **then** the received bytes have the SHA-256 checksum stored for D1. |
| AC-6.3 | **When** dave downloads D1, **then** the API responds 404. |

#### US-7 – Search `M`

> As a **Reader**, I want to search all my repositories with a natural-language query or an exact term, so that I find documents without knowing their name or location.

**Requirements:** REQ-REP-3, REQ-SRCH-1, REQ-SRCH-2, REQ-SRCH-3, REQ-SRCH-4, REQ-SRCH-6

| ID | Acceptance criterion |
|---|---|
| AC-7.1 | **When** carol searches "2024-117", **then** D1 is among the first 10 hits. |
| AC-7.2 | **When** carol searches for a paraphrase of D1's content that shares no keyword with it (from the evaluation set, NFR-3), **then** D1 is among the first 10 hits. |
| AC-7.3 | **When** carol searches, **then** each hit contains document ID and name, repository ID and name, page number and a text excerpt, and hits are ordered by descending relevance. |
| AC-7.4 | **When** carol restricts the search to R1, **then** only hits from R1 are returned. |
| AC-7.5 | **Given** a document with status `pending`, `processing` or `failed` contains "2024-117", **when** carol searches "2024-117", **then** that document is not among the hits. |
| AC-7.6 | **Given** D1 contains "2024-117" on several pages, **when** carol searches "2024-117", **then** D1 appears exactly once among the hits. |
| AC-7.7 | **Given** another document in R1 contains "Rechnung", "2024-117" and "Entwurf", **when** carol searches with the filter ("Rechnung" OR "Rahmenvertrag") AND "2024-117" AND NOT "Entwurf" and no query, **then** D1 is among the hits and that document is not. |

#### US-8 – Permission-safe search `M`

> As a **Repo Admin**, I want search to show only documents the searcher may read, and access changes to apply immediately, so that confidential documents never leak.

**Requirements:** REQ-ACL-5, REQ-ACL-6

| ID | Acceptance criterion |
|---|---|
| AC-8.1 | **When** dave searches "2024-117", **then** D1 does not appear in the hits and the total hit count does not include it. |
| AC-8.2 | **Given** carol found D1, **when** alice revokes carol's role in R1 and carol repeats the search immediately, **then** D1 does not appear. |
| AC-8.3 | **When** admin searches "2024-117", **then** D1 appears although admin holds no role in R1. |
| AC-8.4 | AC-7.x and AC-8.x run as automated tests for every role and are part of CI. |

#### US-9 – Deactivate documents `M`

> As a **Contributor**, I want to deactivate my own wrongly uploaded documents (and as Repo Admin any document), so that they no longer appear anywhere.

**Requirements:** REQ-DOC-6, REQ-DOC-7

| ID | Acceptance criterion |
|---|---|
| AC-9.1 | **When** bob deactivates D1, **then** with the next request it is gone from listing, download (404) and search. |
| AC-9.2 | **Given** alice uploaded a document to R1, **when** bob tries to deactivate it, **then** the API responds 403. |
| AC-9.3 | **When** alice deactivates D1, **then** the request succeeds. |
| AC-9.4 | **Given** D1 was deactivated, **then** its original and metadata still exist in storage (verified by database/storage inspection, not via the API). |

#### US-13 – Generated answers `M`

> As a **Reader**, I want a generated answer to my question with page-level source references, so that I get the information without reading every hit.

**Requirements:** REQ-ANS-1, REQ-ANS-2, REQ-ANS-3, REQ-ANS-4

| ID | Acceptance criterion |
|---|---|
| AC-13.1 | **When** carol asks a question from the evaluation set whose answer is contained in D1 (NFR-3), **then** the response contains a generated answer and a source reference to D1 with the page number of the passage. |
| AC-13.2 | **When** carol asks a question, **then** every source reference contains document ID and name, repository ID and name and page number, and refers to a passage carol can find by search. |
| AC-13.3 | **When** dave asks the same question as in AC-13.1, **then** no source reference points to D1 and no passage of D1 was used to generate the answer. |
| AC-13.4 | **Given** carol's role in R1 was revoked, **when** carol repeats the question immediately, **then** no source reference points to D1. |
| AC-13.5 | **When** erin asks any question, **then** the API states that no answer is available and does not return a generated answer. |
| AC-13.6 | AC-13.3 and AC-13.4 run as automated tests and are part of CI. |
| AC-13.7 | **When** carol asks a question from the evaluation set that no document of the corpus answers (NFR-3), **then** the API states that no answer is available and does not return a generated answer. |

### 3.4 Should stories

| ID | Priority | Story | Requirements |
|---|---|---|---|
| US-10 | S | As a **Repo Admin**, I want to see documents whose processing failed and restart processing, so that no document silently stays unsearchable. | REQ-ING-5, REQ-ING-6 |
| US-11 | S | As a **Global Admin**, I want to deactivate a whole repository, so that obsolete collections disappear without data loss. | REQ-REP-4 |
| US-12 | S | As a **developer of another system**, I want to access the API with an API key bound to a user, so that scripts can upload and search without interactive login. | REQ-AUT-3 |
| US-16 | S | As a **Global Admin**, I want to enable or disable an external language model provider for answers for the whole system, so that we get faster or better answers when local hardware is too slow, and can stop sending passages out at any time. | REQ-ANS-5 |
| US-17 | S | As a **Reader**, I want to narrow a search by repository, document name, uploader, upload time and kind of match, so that I can pick the right candidate documents among many hits. | REQ-SRCH-7, REQ-SRCH-8, REQ-SRCH-9 |
| US-18 | S | As a **Reader**, I want to collect documents, or single passages of them, from several repositories into a named context and ask questions about only those, so that answers are based on the documents and passages I chose. | REQ-CTX-1, REQ-CTX-2, REQ-CTX-3, REQ-CTX-4, REQ-CTX-5 |
| US-19 | S | As a **Reader**, I want to see the passages I may read on a two-dimensional map of meaning and place a question in it, so that I understand why semantic search and answers find the passages they find. | REQ-MAP-1, REQ-MAP-2, REQ-MAP-3 |
| US-20 | S | As a **Global Admin**, I want to define extraction templates such as "Invoice" with typed fields once for all repositories, and as a **Repo Admin**, I want to enable them for my repository, define templates of my own and set a default, so that documents of a kind carry the same structured data everywhere. | REQ-EXT-1, REQ-EXT-2, REQ-EXT-3, REQ-EXT-4 |
| US-21 | S | As a **Contributor**, I want to choose a template when I upload a document, or later, and have its fields filled from the document automatically, so that I do not have to type invoice numbers, dates and amounts. | REQ-EXT-5, REQ-EXT-6, REQ-EXT-7, REQ-EXT-8, NFR-10 |
| US-22 | S | As a **Contributor**, I want to correct or clear a wrongly extracted value of my document, so that search and other readers rely on correct data. | REQ-EXT-8, REQ-EXT-9 |
| US-23 | S | As a **Reader**, I want to filter, count, sort and find documents by their extracted values, e.g. invoices of one vendor above 1,000 € in the third quarter, newest first, so that I find documents by what they are about, not only by their words. | REQ-SRCH-10, REQ-SRCH-11, REQ-SRCH-12, REQ-SRCH-13 |
| US-24 | S | As a **Reader**, I want to ask follow-up questions that refer to earlier questions and answers, and to see an answer while it is being written, so that I can explore a topic in a conversation without restating it and without waiting for a blank screen. | REQ-ANS-6, REQ-ANS-7 |
| US-25 | S | As a **Global Admin**, I want to enable or disable an external language model provider for field extraction, separately from answers, so that templates are filled quickly when local hardware is too slow, and I can stop sending document text out at any time. | REQ-EXT-6, REQ-EXT-10 |

## 4. Functional requirements

### 4.1 Users and authentication

- **REQ-USR-1** [M] (US-1) The system shall provide a bootstrap mechanism (configuration or CLI) that creates the initial Global Admin if none exists, and does nothing otherwise.
- **REQ-USR-2** [M] (US-2) The API shall allow a Global Admin to create, read, list and update users. There shall be no self-registration.
- **REQ-USR-3** [M] (US-2) The API shall allow a Global Admin to deactivate a user. The last active Global Admin shall not be deactivatable.
- **REQ-USR-4** [M] (US-2) A deactivated user's tokens and API keys shall be rejected (401) from the next request on. Their documents and uploader information shall be retained.
- **REQ-USR-5** [S] (US-2) The API shall allow a user to change their own password, and a Global Admin to set a new password for any user.
- **REQ-AUT-1** [M] (US-2) The API shall allow a user to log in with username and password and receive a token with a configurable lifetime (default 60 minutes).
- **REQ-AUT-2** [M] (US-2) The API shall reject every request without valid authentication with 401, except login and health check.
- **REQ-AUT-3** [S] (US-12) The API shall allow a user to create, list and revoke their own API keys. A key is shown in clear text only once at creation, grants exactly the permissions of its user, and can have an optional expiry date.

### 4.2 Repositories and access control

- **REQ-REP-1** [M] (US-3) The API shall allow a Global Admin to create a repository. Repositories are identified by a system-generated ID; names of active repositories shall be unique (case-insensitive).
- **REQ-REP-2** [M] (US-3, US-4) The API shall allow a Global Admin or the repository's Repo Admin to rename a repository, and every member to read its name and ID.
- **REQ-REP-3** [M] (US-4, US-7) The API shall list for a Principal all active repositories in which they hold a role (for a Global Admin: all active repositories).
- **REQ-REP-4** [S] (US-11) The API shall allow a Global Admin to deactivate a repository. This marks the repository and all its documents inactive without physically removing them; the name may then be reused.
- **REQ-ACL-1** [M] (US-3) The API shall allow a Global Admin to assign and revoke the Repo Admin role in any repository.
- **REQ-ACL-2** [M] (US-4) The API shall allow a Repo Admin to grant, change and revoke the Contributor and Reader roles in their repository, identifying the user by username, and to list its members with their roles. An unknown or inactive username shall return 404. A Repo Admin shall not be able to list all users, nor to change or revoke the role of a Repo Admin (only a Global Admin can, REQ-ACL-1).
- **REQ-ACL-3** [M] (US-4) The API shall reject operations not permitted by the Principal's role with 403. For repositories or documents the Principal has no role for, the API shall respond 404.
- **REQ-ACL-4** [M] (US-3) A Global Admin shall have all Repo Admin permissions in every active repository without holding a role there.
- **REQ-ACL-5** [M] (US-8) Every search shall be restricted to active, indexed documents in repositories in which the Principal currently holds a role (Global Admin: all active repositories). Other documents shall not appear in hits, hit counts or excerpts.
- **REQ-ACL-6** [M] (US-8) Changes to roles, user state, repository state and document state shall take effect for listing, download and search with the next request, without reindexing.

### 4.3 Documents

- **REQ-DOC-1** [M] (US-5) The API shall allow a Contributor or Repo Admin to upload a PDF document to a repository, up to a configurable maximum size (default 50 MB).
- **REQ-DOC-2** [M] (US-5) The API shall reject files that are not valid PDFs (415), validated by file content, not by extension or declared MIME type. PDFs that cannot be opened without a password shall be rejected in the same way.
- **REQ-DOC-3** [M] (US-5) The system shall store for each document: ID, repository, name, size, SHA-256 checksum, uploader, upload timestamp and processing status. The original shall be stored unchanged.
- **REQ-DOC-4** [M] (US-6) The API shall allow every member of a repository to list its active documents (paginated) and to read a document's metadata.
- **REQ-DOC-5** [M] (US-6) The API shall allow every member of a repository to download the original of an active document.
- **REQ-DOC-6** [M] (US-9) The API shall allow a Contributor to deactivate documents they uploaded, and a Repo Admin to deactivate any document in their repository. Deactivation shall not physically remove the original or metadata.
- **REQ-DOC-7** [M] (US-9) Inactive documents and documents of inactive repositories shall be excluded from listing, download and search, and shall not be processed. A document deactivated while it is processed shall not become searchable.
- **REQ-DOC-8** [M] (US-5) Every upload shall create a new, independent document. The system shall not keep versions and shall not detect duplicates.

### 4.4 Processing

- **REQ-ING-1** [M] (US-5) The system shall process every uploaded document asynchronously: text extraction (with OCR for pages without a text layer), chunking with page reference, embedding and indexing. The upload request shall not wait for processing.
- **REQ-ING-2** [M] (US-5) The system shall store and the API shall expose a processing status per document: `pending`, `processing`, `indexed`, `failed`. Allowed transitions: `pending → processing → indexed | failed`; `failed → pending` on retry (REQ-ING-6); `processing → pending` on recovery after a worker interruption (NFR-7); `pending → failed` if the job cannot be delivered to a worker.
- **REQ-ING-3** [M] (US-5, US-10) When processing fails or exceeds a configurable timeout (default 10 minutes per document), the system shall set the status `failed` and store the error message and the failed step.
- **REQ-ING-4** [M] (US-5) Processing shall be idempotent: repeating it for a document shall replace that document's chunks and index entries and never create duplicates.
- **REQ-ING-5** [S] (US-10) The API shall allow a Repo Admin to list the failed documents of their repositories, and a Global Admin those of all repositories, with document name, repository, failed step and error message.
- **REQ-ING-6** [S] (US-10) The API shall allow a Repo Admin or Global Admin to restart processing of a failed document.

### 4.5 Search

- **REQ-SRCH-1** [M] (US-7) The API shall accept a free-text query (1–500 characters), a boolean filter (REQ-SRCH-6), field conditions (REQ-SRCH-10) or a combination of them, and search all repositories accessible to the Principal (REQ-ACL-5), optionally restricted to a list of repository IDs.
- **REQ-SRCH-2** [M] (US-7) The system shall combine lexical (keyword) and semantic (embedding) matching in one ranked result list.
- **REQ-SRCH-3** [M] (US-7) Each hit shall represent one document and contain document ID and name, repository ID and name, and the page number and a text excerpt of its best-matching passage. A document shall appear at most once in a result list. Hits shall be ordered by relevance and paginated (default 10 per page), and the response shall state the total number of hits.
- **REQ-SRCH-4** [M] (US-7) For queries consisting of an identifier-like term (e.g. a contract number or name), the document containing that term shall rank within the first 10 hits. The share of exact-term queries of the evaluation set for which this must hold is the exact-term target of NFR-3.
- **REQ-SRCH-5** [S] (US-7) The system shall support documents and queries in German and English, including queries in one language matching documents in the other (semantic part).
- **REQ-SRCH-6** [S] (US-7) The API shall accept a boolean filter of terms combined with AND, OR and NOT and nested in groups (at most 6 levels and 20 terms, each 1–200 characters). A term holds for a document if one of its passages contains it as a phrase, in the passage's language or word for word; the filter is evaluated per document, so terms combined with AND may be on different pages. Only documents for which the filter holds are hits; a query, if given, ranks them, otherwise they are ranked by the number of filter terms in their best passage.
- **REQ-SRCH-7** [S] (US-17) The API shall accept, together with the query, filters on document name (case-insensitive substring), uploader (list of user IDs), upload time (from inclusive, to exclusive) and document IDs. Filters are combined with each other and with the repository restriction by AND, and applied before ranking: filtered-out documents shall not appear in hits, hit counts, excerpts or facets. A listed document or uploader the Principal cannot search simply matches nothing.
- **REQ-SRCH-8** [S] (US-17) The API shall allow restricting a search to any non-empty combination of keyword, exact-term and semantic matching, and raising, but not lowering, the minimum semantic similarity of a match.
- **REQ-SRCH-9** [S] (US-17) Each hit shall also contain the document's uploader and upload timestamp. The response shall state, for the whole filtered result list, the number of hits per repository and per uploader, with their names.
- **REQ-SRCH-10** [S] (US-23) The API shall accept, together with the other filters, up to 10 field conditions, each naming a template, one of its fields, an operator and a value: for text fields *equals* (case-insensitive) and *contains*; for number and date fields *equals*, *at least* and *below*; for choice fields *any of* a list of choices; and for every type *has a value*. A document matches a condition if its extracted value (REQ-EXT-6, REQ-EXT-9) satisfies it. Conditions are combined with each other and with the other filters by AND and applied before ranking, counting and facets (REQ-SRCH-7). An unknown field of a template shall return 422; a template the Principal cannot see simply matches nothing. A search without query text and without a positive filter term returns all documents matching the filters.
- **REQ-SRCH-11** [S] (US-23) The API shall accept up to 3 text or choice fields as facets and state, for the whole filtered result list, the number of hits per value of each (at most 20 values per field, by descending count), with the number of hits without a value.
- **REQ-SRCH-12** [S] (US-23) The API shall allow ordering a result list by one field, ascending or descending, instead of by relevance; documents without a value come last, and ties are ordered by relevance. A search without query text and without a positive filter term is ordered by upload time, newest first, unless a field order is given.
- **REQ-SRCH-13** [S] (US-23) Extracted values shall take part in keyword, exact-term and semantic matching, so that a query for a value (e.g. an invoice number) finds the document even if its text was not recognized. Each hit shall contain the name of the document's template and its extracted values with field label and type.

### 4.6 Answers

- **REQ-ANS-1** [M] (US-13) The API shall accept a question (1–500 characters), optionally restricted to a list of repository IDs, and return an answer in natural language generated only from passages found by search (REQ-SRCH-1) for the same Principal.
- **REQ-ANS-2** [M] (US-13) Each answer shall contain a source reference for every passage it is based on: document ID and name, repository ID and name and page number.
- **REQ-ANS-3** [M] (US-13) Answers are subject to the same access restriction as search (REQ-ACL-5, REQ-ACL-6): only passages the Principal may currently find shall be used to generate the answer or appear as sources.
- **REQ-ANS-4** [M] (US-13) If search returns no relevant passage for a question, the API shall state that no answer is available instead of generating one.
- **REQ-ANS-5** [S] (US-16) The API shall allow a Global Admin to enable and disable answer generation by an external language model provider for the whole system, and to read the current setting. It shall be disabled by default. While it is disabled, no question or passage shall be sent outside the deployment; a change shall take effect with the next answer request.
- **REQ-ANS-6** [S] (US-24) A question, also one about a context, may carry up to 3 earlier questions and answers of the conversation. The question shall then be answered as the standalone question the answer provider rewrites it to from them, as in REQ-ANS-1…5; the response shall contain that question. Earlier questions and answers are not stored, and they are sent outside the deployment only under the same condition as passages (REQ-ANS-5).
- **REQ-ANS-7** [S] (US-24) The API shall also deliver an answer as a stream: the source references of the passages sent to the model first, then the answer text in pieces as it is generated, then the same final response as without streaming. A failure during generation shall end the stream with an error in the format of NFR-8; a failure before generation shall be returned as an error response as without streaming.

### 4.7 Contexts

- **REQ-CTX-1** [S] (US-18) The API shall allow every user to create, list, rename and delete their own contexts: named selections (name of 1–100 characters) of at most 100 documents and at most 100 single passages (REQ-CTX-5). A context is visible only to its owner; for every other user, Global Admins included, it does not exist (404). Deleting a context removes it physically; the documents are not affected.
- **REQ-CTX-2** [S] (US-18) The API shall allow the owner to add to a context any active document they may read, from any of their repositories, and to remove any document from it. Adding a document the owner may not read shall return 404.
- **REQ-CTX-3** [S] (US-18) Reading a context shall list only the documents and passages of documents its owner may currently read (REQ-ACL-5, REQ-ACL-6), and the number of selected documents and passages that are currently not available. Access changes shall not change the stored selection.
- **REQ-CTX-4** [S] (US-18) The API shall accept a question about a context and answer it as in REQ-ANS-1…4, generated only from passages of the context's documents and from its single passages that the owner may currently search. Since the owner chose them, the passages need no relevance to the question (REQ-ANS-4 does not apply): the best-ranked ones that fit the prompt are sent to the model, which states when they do not answer the question. If none of them is available, the API shall state that no answer is available.
- **REQ-CTX-5** [S] (US-18) The API shall allow the owner to add to a context a single passage of a search hit (the hit's best passage) of an active document they may read, without the rest of the document, and to remove it. Adding a passage that does not exist or of a document the owner may not read shall return 404. A selected passage is removed from the context when its document is processed again.

### 4.8 Passage map

- **REQ-MAP-1** [S] (US-19) The API shall return, for the embedded passages of the active, indexed documents the Principal may currently search (REQ-ACL-5, REQ-ACL-6), optionally restricted to a list of repository IDs, a position in two dimensions per passage, computed from the passage embeddings so that passages with similar meaning lie close together. Each passage shall carry document ID and name, repository ID and name, page, language and an excerpt. A listed repository without a role shall return 404.
- **REQ-MAP-2** [S] (US-19) The map shall contain at most 2,000 passages, those of the most recently uploaded documents, and state the total number of embedded passages in scope. Positions shall not change between requests while the passages in the map are unchanged.
- **REQ-MAP-3** [S] (US-19) The API shall accept an optional question (1–500 characters), place it in the same map and return its 10 most similar passages of the map with their cosine similarity, together with the minimum similarities of search and answers. If the question cannot be embedded, the API shall return the map without the question and say so.

### 4.9 Data extraction

- **REQ-EXT-1** [S] (US-20) The API shall allow a Global Admin to create global extraction templates and a Repo Admin (or Global Admin) to create templates of their repository. A template has a name (1–100 characters, unique case-insensitively among the active templates of the same repository or among the active global templates), an optional description (at most 500 characters) and 1–30 fields. A field has a key (lowercase letter followed by up to 39 lowercase letters, digits or `_`, unique in the template), a label (1–100 characters), a type (`text`, `number`, `date` or `choice`), for `choice` 1–50 choices of 1–100 characters, and an optional instruction for the extraction (at most 500 characters).
- **REQ-EXT-2** [S] (US-20) Whoever may create a template may change its name, description, field labels and instructions, add fields and choices, and remove fields; a field's key and type cannot be changed. Removing a field deletes its values. Every change increases the template's version; documents extracted with an earlier version are marked as outdated, and a change does not start extraction by itself. Whoever may create a template may deactivate it: it can then no longer be chosen, it is removed as a default, and documents keep their values.
- **REQ-EXT-3** [S] (US-20) The API shall allow a Repo Admin to enable and disable active global templates for their repository and to set or clear the repository's default template. The templates available in a repository are its own active templates and the enabled active global templates; the default is one of them. Every member of a repository shall be able to list its available templates with their fields, and every user to list the active global templates.
- **REQ-EXT-4** [S] (US-20) Template management shall follow the access rules of REQ-ACL-3: a repository template does not exist (404) for users without a role in its repository, and changing a template without the needed role returns 403.
- **REQ-EXT-5** [S] (US-21) The upload (REQ-DOC-1) shall accept an optional template available in the repository, or explicitly none; without either, the repository's default template is used. A template that is not available in the repository shall return 422.
- **REQ-EXT-6** [S] (US-21) After a document with a template has reached `indexed`, the system shall extract the template's fields asynchronously from the document's text with the local language model, or with the external provider while a Global Admin has enabled it for extraction (REQ-EXT-10); otherwise no text is sent outside the deployment, regardless of REQ-ANS-5. Each extracted value is checked against its field's type and stored with the page it was found on and the text it is written as there, if that text is in the document's text; a value that does not fit its type is left empty. The system shall store and the API shall expose an extraction status per document: `pending`, `extracting`, `extracted`, `failed` (with error message), with the same timeout, recovery and undeliverable-job rules as processing (REQ-ING-3, NFR-7). Inactive documents are not extracted (REQ-DOC-7).
- **REQ-EXT-7** [S] (US-21) The API shall allow a Contributor for documents they uploaded, and a Repo Admin for any document of their repository, to set, change or clear a document's template and to restart its extraction. Setting a template or restarting starts extraction (when the document is `indexed`); clearing it deletes the document's values. Reprocessing a document (REQ-ING-6) extracts it again after it is indexed.
- **REQ-EXT-8** [S] (US-21, US-22) The API shall allow every member of a repository to read a document's template, template version, extraction status and its values, each with field key, label, type, page, the text it is written as in the document (REQ-EXT-6), and whether it was set manually.
- **REQ-EXT-9** [S] (US-22) The API shall allow a Contributor for documents they uploaded, and a Repo Admin for any document, to set or clear the value of a field of the document's template. A value that does not fit the field's type shall return 422. A manually set value is kept when the document is extracted again, until it is cleared.
- **REQ-EXT-10** [S] (US-25) The API shall allow a Global Admin to enable and disable field extraction by an external language model provider for the whole system, independently of REQ-ANS-5, and to read the current setting. It shall be disabled by default. While it is enabled, the template's fields and the document text sent for extraction (REQ-EXT-6) leave the deployment; while it is disabled, no document text shall be sent outside the deployment. A change shall take effect with the next extraction.

## 5. Non-functional requirements

Run measurements on a test corpus of ≥ 200 PDFs (≈ 4,000 pages, of which ≥ 10 % scanned). Size the deployment for the workload and document the hardware, service replica counts, and measured results per release.

The target values below are first estimates. Confirm them during MVP validation. Document any adjustment and its rationale alongside the baseline measurements in the same pull request.

- **NFR-1 Search performance** [M] – P95 ≤ 3 s with 5 concurrent users sending evaluation-set queries (NFR-3) for 5 minutes, while no document is being processed. The same load test is repeated while one worker processes documents; that result is documented but has no target. *Test:* load test script.
- **NFR-2 Processing time** [M] – On one otherwise idle worker, the PDFs of a reference set (5 born-digital and 5 scanned, about 20 pages each) reach `indexed` after upload in on average ≤ 3 minutes (born-digital) and ≤ 6 minutes (scanned), and none of them reaches the processing timeout (REQ-ING-3). *Test:* timed script.
- **NFR-3 Search quality** [M] – The repository contains an evaluation set of ≥ 30 queries (German and English; ≥ 10 exact-term, ≥ 10 paraphrase) with expected documents, ≥ 10 questions with expected source documents (US-13), and ≥ 5 questions that no document of the corpus answers (REQ-ANS-4). Targets: expected document in the top 10 for ≥ 90 % of exact-term queries; Recall@10 ≥ 0.7 over all queries. *Test:* evaluation script.
- **NFR-4 Security** [M] – Passwords stored as salted hashes with a deliberately slow algorithm, API keys only as hashes; tokens signed and expiring; no passwords, tokens, API keys or document text in logs; external traffic only over TLS. *Test:* automated tests for stored hashes, rejected expired or tampered tokens (401), log contents and refused plain HTTP; the hashing algorithm is checked in code review.
- **NFR-7 Robustness** [S] – A document whose worker is stopped during processing reaches `indexed` or `failed` within three times the processing timeout (REQ-ING-3) after the worker restarts. *Test:* automated kill-and-restart test.
- **NFR-8 API documentation** [M] – The running service publishes an OpenAPI 3 specification of all endpoints, generated from the code; every error response generated by the API uses one JSON format with code and message. *Test:* CI validates the published specification and the body of every documented error status.
- **NFR-9 Answer time** [M] – P95 ≤ 60 s with the local answer model for one user asking each evaluation-set question (NFR-3) three times, while no document is being processed. The same run is repeated while one worker processes documents; that result is documented but has no target. *Test:* timed script.
- **NFR-10 Extraction quality** [S] – The repository contains an extraction evaluation set of ≥ 20 invoices (German and English, ≥ 5 scanned) with expected values for the fields of the "Invoice" sample template. Targets: ≥ 85 % of expected values extracted exactly (after normalization of numbers and dates), and ≤ 5 % of fields filled with a value where none is expected. The time per document on one otherwise idle worker is documented, without a target. *Test:* evaluation script.

## 6. Glossary

| Term | Definition |
|---|---|
| Principal | A user authenticated by token or API key. |
| Repository | Named container of documents and the unit of access control. Identified by a system-generated ID. |
| Document | An uploaded file plus metadata, stored in exactly one repository. |
| Original | The file exactly as uploaded; never modified. |
| Uploader | The user who uploaded a document; used for Contributor deactivation rights. |
| Chunk | A text passage of a document with page reference; the unit of search. |
| Hit | A search result for one document: its best-matching chunk with document, repository, page and excerpt. |
| Processing status | `pending`, `processing`, `indexed` or `failed`. |
| Answer provider | The language model that generates answers: the local answer model (default) or an external provider, if a Global Admin has enabled it (REQ-ANS-5). |
| Recall@10 | Share of a query's expected documents that appear in its top 10 hits, averaged over all queries. |
| Context | A user's named selection of documents from one or more repositories, to ask questions about only those documents (US-18). |
| Passage map | Two-dimensional layout of passage embeddings, in which passages with similar meaning lie close together; distances between groups are not to scale (US-19). |
| Facet | Number of hits of a filtered result list per repository, per uploader or per value of an extracted field, offered as filter values (REQ-SRCH-9, REQ-SRCH-11). |
| Extraction template | A named set of typed fields, global or of one repository, that the system fills from a document's text (US-20, US-21). |
| Extracted value | The value of one template field for one document, extracted by the language model or set manually (REQ-EXT-6, REQ-EXT-9). |
| Inactive | Soft-deleted: data is retained. Inactive documents and repositories are excluded from listing, download and search; inactive users cannot authenticate. |
