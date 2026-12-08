---
status: proposed
date: 2026-12-08
---

# Stream answers and rewrite follow-up questions

## Context and Problem Statement

With the local answer model on CPU, an answer takes up to a minute (NFR-9), and until now the client showed nothing but a spinner for that time.
Questions were also independent ([ADR-0017](0017-answer-questions-about-saved-contexts-through-filtered-search.md), rule 8): a follow-up such as "And what is its notice period?" was searched as written, found nothing about "its", and got no answer.
Users want to see an answer while it is written and to ask follow-up questions in a conversation (US-24).
Retrieval, relevance rule, prompt and provider selection must stay those of [ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md), and the access check of [ADR-0005](0005-filter-search-by-repository-at-query-time.md) must still apply to every question.
How is an answer delivered while it is generated, and how is a follow-up question answered?

## Decision Drivers

* Perceived answer time: the first words should appear long before the whole answer is done (NFR-9).
* One retrieval path and one relevance rule for every answer, also for follow-ups and in contexts (REQ-ANS-3, REQ-ANS-4, REQ-CTX-4).
* A follow-up question must be resolved against the conversation before retrieval; the conversation itself must not widen what may be used for an answer (REQ-ANS-3, REQ-ANS-6).
* The prompt budget of ADR-0010 stays as it is: earlier passages are not carried into later prompts.
* Earlier questions and answers leave the deployment only when passages may (REQ-ANS-5).
* Errors before generation keep their HTTP status, so clients and tests handle them as before (NFR-8).
* No server-side conversation state: answers are still not stored.

## Considered Options

Delivery:

* Server-sent events over a `POST` response (`text/event-stream`)
* WebSocket
* Polling a stored answer job

Follow-ups:

* Rewrite the follow-up into a standalone question with the answer provider, then answer that question as any other
* Put the conversation into the answer prompt and search with the follow-up as written
* Search with the follow-up concatenated with the earlier questions, without a model call
* Store conversations on the server

## Decision Outcome

Chosen options: "Server-sent events over a `POST` response", because it is plain HTTP through the same authentication, middleware and reverse proxy, and "Rewrite the follow-up into a standalone question", because it is the only option that fixes retrieval itself while the rest of the answer path stays unchanged.

Rules:

1. **Streaming endpoints.**
   `POST /answers/stream` and `POST /contexts/{id}/answers/stream` take the same body as their non-streaming counterparts and answer with `text/event-stream`: `start` (the sources sent to the model, none cited yet, `semantic`, `search_question`), `delta` (the next piece of text, repeated), then `done` (the same body as `/answers`, which replaces the pieces), or `error` (an `ErrorResponse`) if generation fails after `start`.
   Without a relevant passage the stream holds only `done`.
2. **Errors before generation keep their status.**
   The use case is a generator that does everything up to the model call (scope, rewrite, retrieval, provider, concurrency slot) before its first event; the router takes that first event before it sends the response, so those errors are mapped to 401, 404, 422 or 503 as without streaming.
3. **Concurrency and time limits are those of ADR-0010.**
   The concurrency slot is held from `start` until the stream ends or is closed, also when the client goes away; the answer timeout bounds the whole stream, not each read.
4. **Pieces are raw; `done` is final.**
   Markers to unknown passages are removed only from the final answer, as before; the client replaces the streamed text by `done.answer` and marks the cited sources then.
5. **Follow-up questions.**
   A question may carry up to 3 earlier turns (question and answer text, as the client showed them).
   The answer provider selected by ADR-0010 first rewrites the follow-up into a standalone question with a separate prompt (no passages, at most 96 output tokens, the conversation quoted as data and `[n]` markers removed from earlier answers); that question is searched, checked for relevance and answered exactly like a new question, and returned as `search_question`.
   An empty rewrite falls back to the follow-up as written; a failing rewrite is a failing answer model (503).
6. **No conversation state on the server.**
   The client holds the conversation and sends the turns with each follow-up; nothing is stored, and a new conversation is just a request without turns.
   Earlier answers came from passages the user could read then; they only shape the search question, never become a source, so revoked access still takes effect with the next question.
7. **Proxy.**
   The reverse proxy does not compress the stream paths, so every piece is forwarded at once.

### Consequences

* Good, because the first words appear after retrieval and prompt processing instead of after the whole answer, and the sources are visible from the start.
* Good, because every follow-up goes through the same retrieval, filter, relevance rule and prompt as a new question; there is still one answer path.
* Good, because the answer prompt and its budget do not grow with the conversation.
* Bad, because a follow-up costs a second model call: a short one, but on CPU it adds several seconds before retrieval can start.
* Bad, because a wrong rewrite searches for the wrong thing; the response shows `search_question`, so the user sees what was searched and can ask again without the conversation.
* Bad, because earlier answers sent by the client are not verified; a client can put any text into them, but it only changes the search question of its own request, within its own scope.
* Neutral, because the non-streaming endpoints stay for scripts and tests; both share the use case.

### Confirmation

* Unit tests of the API: event order `start`, `delta`…, `done`; `done` equals the `/answers` body; only `done` without a relevant passage; errors before generation keep their status; a model failure after `start` ends with `error` and releases the slot; the concurrency limit applies to streams.
* Unit tests of follow-ups: the rewrite prompt quotes the conversation and has no passages; the rewritten question is embedded, searched and returned; no rewrite without turns; at most 3 turns; a failing rewrite gives 503.
* Unit tests of the chat completions adapter with a stubbed transport: pieces are parsed from `data:` lines, `[DONE]` ends the stream, failures carry no prompt text.
* Web client tests: the stream reader handles pieces split anywhere and `error` events; a follow-up sends the last turns.

## Pros and Cons of the Options

### Server-sent events over a `POST` response

* Good, because it is one HTTP request with the usual bearer token and error handling; the browser reads it with `fetch`.
* Good, because the chat completions API of the answer model streams the same way, so pieces are forwarded as they arrive.
* Bad, because `EventSource` cannot send a body or a header, so the client parses the stream itself (a few lines).

### WebSocket

* Good, because it allows several questions over one connection.
* Bad, because it needs its own authentication, error format and proxy configuration, for a one-way stream.

### Polling a stored answer job

* Good, because it survives a reload.
* Bad, because it stores answers on the server, which ADR-0017 avoids, and adds a job table and its cleanup.

### Rewrite the follow-up into a standalone question

* Good, because retrieval gets a question that names its subject.
* Good, because the rest of the answer path is unchanged.
* Bad, because of the extra model call.

### Conversation in the answer prompt, search with the follow-up as written

* Good, because there is no extra call.
* Bad, because retrieval still searches for "its notice period" and finds nothing relevant, so REQ-ANS-4 gives no answer.

### Search with the follow-up concatenated with the earlier questions

* Good, because it needs no model call.
* Bad, because earlier subjects dilute the vector and keyword match of the new question, and a change of subject keeps finding the old one.

### Store conversations on the server

* Good, because conversations survive a reload and could be shared.
* Bad, because the server would keep answers derived from documents whose access may later be revoked, and it adds state, retention and deletion rules for a Should feature.

## More Information

* Amends [ADR-0017](0017-answer-questions-about-saved-contexts-through-filtered-search.md), rule 8, and extends [ADR-0010](0010-generate-answers-locally-with-opt-in-external-provider.md) (same provider selection, limits and relevance rule).
* Requirements: US-24, REQ-ANS-6, REQ-ANS-7.
