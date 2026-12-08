"""Documents: upload (US-5), list, metadata and download (US-6), deactivate (US-9)."""

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.pagination import DEFAULT_PAGE_SIZE, Limit, Offset
from intellidoc_platform.adapters.inbound.http.schemas import (
    DocumentListResponse,
    DocumentResponse,
)
from intellidoc_platform.adapters.inbound.http.uploads import FILE_FIELD, receive_file
from intellidoc_platform.application.documents import PDF_CONTENT_TYPE
from intellidoc_platform.domain.extraction import DEFAULT_TEMPLATE, NO_TEMPLATE, TemplateChoice

repository_documents = APIRouter(
    prefix="/repositories/{repository_id}/documents", tags=["documents"]
)
router = APIRouter(prefix="/documents", tags=["documents"])

# The body is parsed as a stream, not by FastAPI, so its schema is declared here (ADR-0012).
_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": [FILE_FIELD],
                    "properties": {
                        FILE_FIELD: {
                            "type": "string",
                            "format": "binary",
                            "description": "The PDF; validated by its content",
                        }
                    },
                }
            }
        },
    }
}

_NO_TEMPLATE = "none"
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"

TemplateParameter = Annotated[
    str | None,
    Query(
        alias="template",
        pattern=f"^({_NO_TEMPLATE}|{_UUID})$",
        description=(
            "Extraction template (REQ-EXT-5): the ID of a template available in the repository, "
            "or `none`. Left out: the repository's default template, if it has one."
        ),
    ),
]


def template_choice(value: str | None) -> TemplateChoice:
    if value is None:
        return DEFAULT_TEMPLATE
    if value == _NO_TEMPLATE:
        return NO_TEMPLATE
    return TemplateChoice(template_id=UUID(value))


@repository_documents.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a PDF (Contributor)",
    responses=error_responses(401, 403, 404, 413, 415, 422, 503),
    openapi_extra=_UPLOAD_BODY,
)
async def upload_document(
    repository_id: UUID,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
    template: TemplateParameter = None,
) -> DocumentResponse:
    """REQ-DOC-1..3. Creates a new document with status `pending` (REQ-DOC-8).

    Returns 413 above the size limit, 415 if the file is not a PDF or needs a password, 422 if
    the template is not available in the repository, and 503 if the upload could not be
    completed (try again; a retry creates a new document). With a template, its fields are
    extracted once the document is indexed (REQ-EXT-6).
    """
    choice = template_choice(template)
    documents = services.documents
    await run_in_threadpool(documents.ensure_can_upload, principal, repository_id)
    async with receive_file(
        request, max_bytes=documents.max_upload_bytes, temp_dir=services.upload_temp_dir
    ) as received:
        view = await run_in_threadpool(documents.upload, principal, repository_id, received, choice)
    response.headers["Location"] = request.url_for(
        "read_document", document_id=view.document.id
    ).path
    return DocumentResponse.from_view(view)


@repository_documents.get(
    "",
    summary="List the documents of a repository (Reader)",
    responses=error_responses(401, 404, 422),
)
def list_documents(
    repository_id: UUID,
    principal: CurrentPrincipal,
    services: Services,
    offset: Offset = 0,
    limit: Limit = DEFAULT_PAGE_SIZE,
) -> DocumentListResponse:
    """Active documents, newest upload first (REQ-DOC-4, AC-6.1)."""
    page = services.documents.list_page(principal, repository_id, offset=offset, limit=limit)
    return DocumentListResponse(
        items=[DocumentResponse.from_view(v) for v in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.get(
    "/{document_id}",
    summary="Read a document's metadata (Reader)",
    responses=error_responses(401, 404, 422),
)
def read_document(
    document_id: UUID, principal: CurrentPrincipal, services: Services
) -> DocumentResponse:
    """REQ-DOC-4. Returns 404 for an inactive document or without a role (REQ-ACL-3)."""
    return DocumentResponse.from_view(services.documents.get(principal, document_id))


@router.get(
    "/{document_id}/content",
    summary="Download the original (Reader)",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "The original, unchanged",
            "content": {PDF_CONTENT_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        },
        **error_responses(401, 404, 422, 503),
    },
)
def download_document(
    document_id: UUID, principal: CurrentPrincipal, services: Services
) -> StreamingResponse:
    """REQ-DOC-5. Streams the original with its stored name; any processing status."""
    download = services.documents.open_original(principal, document_id)
    return StreamingResponse(
        download.content.chunks,
        media_type=PDF_CONTENT_TYPE,
        headers={
            "Content-Length": str(download.content.size_bytes),
            "Content-Disposition": content_disposition(download.document.name),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/{document_id}/deactivate",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate a document (uploader or Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def deactivate_document(document_id: UUID, principal: CurrentPrincipal, services: Services) -> None:
    """REQ-DOC-6, REQ-DOC-7. The document disappears from listing and download with the next
    request; its original and metadata stay in storage. A Contributor deactivates documents they
    uploaded, a Repo Admin any document of the repository.
    """
    services.documents.deactivate(principal, document_id)


def content_disposition(name: str) -> str:
    """``attachment`` with an ASCII fallback and the UTF-8 name (RFC 6266, RFC 8187)."""
    fallback = "".join(
        c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name
    )
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"
