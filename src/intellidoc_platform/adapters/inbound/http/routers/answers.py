"""Generated answers with page-level sources (US-13) from what the Principal may search."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import (
    AnswerRequest,
    AnswerResponse,
    search_filter,
)
from intellidoc_platform.adapters.inbound.http.streaming import STREAM_RESPONSE, event_stream

router = APIRouter(prefix="/answers", tags=["answers"])


@router.post(
    "",
    summary="Ask a question (Reader)",
    responses=error_responses(401, 404, 422, 503),
)
def answer(body: AnswerRequest, principal: CurrentPrincipal, services: Services) -> AnswerResponse:
    """A generated answer with a source (document, repository, page) for every passage it is
    based on (REQ-ANS-1, REQ-ANS-2).

    The passages come from the same permission-filtered search as `/search`: only active, indexed
    documents in active repositories in which the Principal currently holds a role (Global Admin:
    all active repositories), read on every request (REQ-ANS-3). A passage is used only if it
    contains the question's exact terms or is semantically close enough to it. Without such a
    passage, or without any repository to search, the response says that no answer is available
    (`answered` false) and no answer is generated (REQ-ANS-4). A listed repository without a role
    returns 404. `filters` narrows the passages as in `/search`.

    With `history`, the question is a follow-up: it is first rewritten into a standalone
    question from the conversation, and that question is searched and answered (REQ-ANS-6).

    503 if the answer provider cannot be determined, the answer model is unavailable or does not
    answer in time, or too many answers are being generated at once. Generating an answer can
    take up to a minute with the local model on CPU; `/answers/stream` shows it as it is written.
    """
    result = services.answers.answer(
        principal,
        body.question,
        body.repository_ids,
        filters=search_filter(body.filters),
        history=body.turns(),
    )
    return AnswerResponse.from_result(result)


@router.post(
    "/stream",
    summary="Ask a question, streaming the answer (Reader)",
    response_class=StreamingResponse,
    responses={**STREAM_RESPONSE, **error_responses(401, 404, 422, 503)},
)
def answer_stream(
    body: AnswerRequest, principal: CurrentPrincipal, services: Services
) -> StreamingResponse:
    """The answer of `/answers` as server-sent events, so it can be shown while it is written
    (ADR-0020):

    * `start`: `{"sources": [...], "semantic": ..., "search_question": ...}`, the passages sent
      to the model, none cited yet;
    * `delta`: `{"text": "..."}`, the next piece of the answer, repeated;
    * `done`: the final `AnswerResponse` of `/answers`, whose `answer` replaces the pieces (markers
      to unknown passages removed, cited sources marked);
    * `error`: an `ErrorResponse` if the model fails after `start`; the stream ends there.

    Without a relevant passage the stream holds only `done` with `answered` false. Errors before
    generation starts return their status as for `/answers`.
    """
    return event_stream(
        services.answers.stream(
            principal,
            body.question,
            body.repository_ids,
            filters=search_filter(body.filters),
            history=body.turns(),
        )
    )
