"""A document's template and extracted values (US-21, US-22)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import (
    DocumentFieldsResponse,
    DocumentTemplateUpdate,
    FieldValueUpdate,
)

router = APIRouter(prefix="/documents/{document_id}/extraction", tags=["extraction"])

FieldKeyPath = Annotated[str, Path(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")]


@router.get(
    "",
    summary="Read a document's extracted values (Reader)",
    responses=error_responses(401, 404, 422),
)
def read_extraction(
    document_id: UUID, principal: CurrentPrincipal, services: Services
) -> DocumentFieldsResponse:
    """The document's template, the state of its extraction and its values (REQ-EXT-8)."""
    return DocumentFieldsResponse.from_view(services.fields.get(principal, document_id))


@router.put(
    "/template",
    summary="Set a document's template (Contributor)",
    responses=error_responses(401, 403, 404, 422),
)
def set_document_template(
    document_id: UUID,
    body: DocumentTemplateUpdate,
    principal: CurrentPrincipal,
    services: Services,
) -> DocumentFieldsResponse:
    """REQ-EXT-7. A new template deletes the old values and starts an extraction once the
    document is indexed; null removes template and values. A Contributor changes only their own
    documents."""
    view = services.fields.set_template(principal, document_id, body.template_id)
    return DocumentFieldsResponse.from_view(view)


@router.post(
    "/restart",
    summary="Extract a document's values again (Contributor)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def restart_extraction(
    document_id: UUID, principal: CurrentPrincipal, services: Services
) -> DocumentFieldsResponse:
    """REQ-EXT-7, e.g. after the template changed or the extraction failed. Values set by a user
    are kept. 409 if the document has no template."""
    return DocumentFieldsResponse.from_view(services.fields.restart(principal, document_id))


@router.put(
    "/values/{key}",
    summary="Set a value (Contributor)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def set_field_value(
    document_id: UUID,
    key: FieldKeyPath,
    body: FieldValueUpdate,
    principal: CurrentPrincipal,
    services: Services,
) -> DocumentFieldsResponse:
    """REQ-EXT-9. The value is marked as set by a user and kept when the document is extracted
    again. 422 if the template has no such field or the value does not fit its type; 409 if the
    document has no template."""
    view = services.fields.set_value(principal, document_id, key, body.value)
    return DocumentFieldsResponse.from_view(view)


@router.delete(
    "/values/{key}",
    summary="Clear a value (Contributor)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def clear_field_value(
    document_id: UUID, key: FieldKeyPath, principal: CurrentPrincipal, services: Services
) -> DocumentFieldsResponse:
    """REQ-EXT-9. The next extraction may fill the field again."""
    return DocumentFieldsResponse.from_view(
        services.fields.set_value(principal, document_id, key, None)
    )
