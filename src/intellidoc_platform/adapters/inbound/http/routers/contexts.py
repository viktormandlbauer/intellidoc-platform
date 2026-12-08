"""Saved contexts (US-18): a user's selection of documents and passages, and questions about
it."""

from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import StreamingResponse

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.pagination import DEFAULT_PAGE_SIZE, Limit, Offset
from intellidoc_platform.adapters.inbound.http.schemas import (
    AnswerResponse,
    ContextCreate,
    ContextListResponse,
    ContextQuestion,
    ContextResponse,
    ContextUpdate,
)
from intellidoc_platform.adapters.inbound.http.streaming import STREAM_RESPONSE, event_stream

router = APIRouter(prefix="/contexts", tags=["contexts"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a context",
    responses=error_responses(401, 404, 409, 422),
)
def create_context(
    body: ContextCreate,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
) -> ContextResponse:
    """A new context of the caller, visible only to them (REQ-CTX-1), optionally with documents
    from any of their repositories (REQ-CTX-2). 404 if the caller cannot read one of the
    documents; nothing is created then. 409 for more than 100 documents.
    """
    view = services.contexts.create(principal, body.name, body.document_ids)
    response.headers["Location"] = request.url_for("read_context", context_id=view.context.id).path
    return ContextResponse.from_view(view)


@router.get(
    "",
    summary="List the caller's contexts",
    responses=error_responses(401, 422),
)
def list_contexts(
    principal: CurrentPrincipal,
    services: Services,
    offset: Offset = 0,
    limit: Limit = DEFAULT_PAGE_SIZE,
) -> ContextListResponse:
    """The caller's own contexts, most recently changed first (REQ-CTX-1)."""
    page = services.contexts.list_page(principal, offset=offset, limit=limit)
    return ContextListResponse.from_page(page)


@router.get(
    "/{context_id}",
    summary="Read a context",
    responses=error_responses(401, 404, 422),
)
def read_context(
    context_id: UUID, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    """The context with the selected documents the caller may read now, and the number of
    those they may not (REQ-CTX-3). 404 for a context of another user, also for Global Admins.
    """
    return ContextResponse.from_view(services.contexts.get(principal, context_id))


@router.patch(
    "/{context_id}",
    summary="Rename a context",
    responses=error_responses(401, 404, 422),
)
def rename_context(
    context_id: UUID, body: ContextUpdate, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    return ContextResponse.from_view(services.contexts.rename(principal, context_id, body.name))


@router.delete(
    "/{context_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a context",
    responses=error_responses(401, 404, 422),
)
def delete_context(context_id: UUID, principal: CurrentPrincipal, services: Services) -> None:
    """Deletes the context and its selection; the documents are not affected (REQ-CTX-1)."""
    services.contexts.delete(principal, context_id)


@router.put(
    "/{context_id}/documents/{document_id}",
    summary="Add a document to a context",
    responses=error_responses(401, 404, 409, 422),
)
def add_context_document(
    context_id: UUID, document_id: UUID, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    """Selects a document the caller may read, from any of their repositories; selecting it
    again changes nothing (REQ-CTX-2). 404 if the caller cannot read the document, 409 if the
    context holds 100 documents already.
    """
    view = services.contexts.add_document(principal, context_id, document_id)
    return ContextResponse.from_view(view)


@router.delete(
    "/{context_id}/documents/{document_id}",
    summary="Remove a document from a context",
    responses=error_responses(401, 404, 422),
)
def remove_context_document(
    context_id: UUID, document_id: UUID, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    """Removes the document from the selection; removing one that is not selected changes
    nothing. Returns the context."""
    view = services.contexts.remove_document(principal, context_id, document_id)
    return ContextResponse.from_view(view)


@router.put(
    "/{context_id}/passages/{passage_id}",
    summary="Add a single passage to a context",
    responses=error_responses(401, 404, 409, 422),
)
def add_context_passage(
    context_id: UUID, passage_id: UUID, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    """Selects one passage (a search hit's `passage_id`) of a document the caller may read,
    without the rest of the document; selecting it again changes nothing (REQ-CTX-5). Questions
    about the context then also search this passage. 404 if the passage does not exist or the
    caller cannot read its document, 409 if the context holds 100 passages already. A passage
    goes away when its document is processed again.
    """
    view = services.contexts.add_passage(principal, context_id, passage_id)
    return ContextResponse.from_view(view)


@router.delete(
    "/{context_id}/passages/{passage_id}",
    summary="Remove a single passage from a context",
    responses=error_responses(401, 404, 422),
)
def remove_context_passage(
    context_id: UUID, passage_id: UUID, principal: CurrentPrincipal, services: Services
) -> ContextResponse:
    """Removes the passage from the selection; removing one that is not selected changes
    nothing. Returns the context."""
    view = services.contexts.remove_passage(principal, context_id, passage_id)
    return ContextResponse.from_view(view)


@router.post(
    "/{context_id}/answers",
    summary="Ask a question about a context",
    responses=error_responses(401, 404, 422, 503),
)
def ask_context(
    context_id: UUID, body: ContextQuestion, principal: CurrentPrincipal, services: Services
) -> AnswerResponse:
    """A generated answer from the context's documents and passages only, with a source for
    every passage (REQ-CTX-4, REQ-CTX-5). Retrieval, relevance rule, limits and follow-up
    questions (`history`) are those of `/answers`: only selected passages and passages of
    selected documents the caller may currently search are used, and without a relevant one no
    answer is available (`answered` false). 503 as for `/answers`.
    """
    result = services.contexts.ask(principal, context_id, body.question, body.turns())
    return AnswerResponse.from_result(result)


@router.post(
    "/{context_id}/answers/stream",
    summary="Ask a question about a context, streaming the answer",
    response_class=StreamingResponse,
    responses={**STREAM_RESPONSE, **error_responses(401, 404, 422, 503)},
)
def ask_context_stream(
    context_id: UUID, body: ContextQuestion, principal: CurrentPrincipal, services: Services
) -> StreamingResponse:
    """The answer of `/contexts/{context_id}/answers` as the server-sent events of
    `/answers/stream` (ADR-0020)."""
    return event_stream(
        services.contexts.ask_stream(principal, context_id, body.question, body.turns())
    )
