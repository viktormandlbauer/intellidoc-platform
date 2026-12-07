"""The one JSON error format of the API (NFR-8) and the mapping of errors to status codes."""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from intellidoc_platform.adapters.inbound.http.dependencies import ensure_authenticated
from intellidoc_platform.domain.errors import (
    AuthenticationFailed,
    Conflict,
    DocumentTooLarge,
    DomainError,
    Forbidden,
    InvalidValue,
    NotFound,
    ServiceUnavailable,
    UnsupportedDocument,
)

logger = logging.getLogger(__name__)


class ErrorDetail(BaseModel):
    location: list[str | int] = Field(description="Path to the invalid input, e.g. body.username")
    message: str


class ErrorResponse(BaseModel):
    """Body of every error response."""

    code: str = Field(description="Stable, machine-readable error code", examples=["not_found"])
    message: str = Field(description="Human-readable description")
    details: list[ErrorDetail] | None = Field(
        default=None, description="Invalid inputs; only for validation_error"
    )


_STATUS_BY_ERROR: list[tuple[type[DomainError], int]] = [
    (InvalidValue, 422),
    (AuthenticationFailed, 401),
    (Forbidden, 403),
    (NotFound, 404),
    (Conflict, 409),
    (DocumentTooLarge, 413),
    (UnsupportedDocument, 415),
    (ServiceUnavailable, 503),
]

_CODE_BY_STATUS = {
    400: "bad_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    500: "internal_error",
    503: "service_unavailable",
}

_WWW_AUTHENTICATE = {"WWW-Authenticate": "Bearer"}


def status_for(error: DomainError) -> int:
    for error_type, status in _STATUS_BY_ERROR:
        if isinstance(error, error_type):
            return status
    return 500


def error_response(
    status: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, details=details)
    headers = _WWW_AUTHENTICATE if status == 401 else None
    return JSONResponse(
        status_code=status, content=body.model_dump(exclude_none=True), headers=headers
    )


async def _domain_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DomainError)  # noqa: S101  # registered for DomainError only
    return error_response(status_for(error), error.code, error.message)


async def _http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101  # registered for HTTPException only
    status = error.status_code
    code = _CODE_BY_STATUS.get(status, "http_error")
    try:
        message = HTTPStatus(status).phrase + "."
    except ValueError:
        message = "HTTP error."
    return error_response(status, code, message)


async def _validation_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101  # registered for it only
    if any(item.get("type") == "json_invalid" for item in error.errors()):
        # FastAPI decodes a JSON body before it runs the route's dependencies, so for a body that
        # is not valid JSON the authentication dependency never ran. Authenticate here, so such a
        # request without a valid credential also gets 401 (REQ-AUT-2). This assumes every route
        # with a JSON body requires authentication (login takes a form, health has no body);
        # a public route with a JSON body would need an exception here.
        try:
            await ensure_authenticated(request)
        except AuthenticationFailed as auth_error:
            return error_response(status_for(auth_error), auth_error.code, auth_error.message)
    details = [
        ErrorDetail(location=list(item.get("loc", ())), message=str(item.get("msg", "")))
        for item in error.errors()
    ]
    return error_response(422, "validation_error", "The request is invalid.", details)


async def _unexpected_error(_: Request, error: Exception) -> JSONResponse:
    logger.error("Unhandled error", exc_info=error)
    return error_response(500, "internal_error", "Internal server error.")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unexpected_error)


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI documentation of the error statuses a route can return, all in the one format."""
    responses: dict[int | str, dict[str, Any]] = {}
    for status in sorted({*statuses, 500}):
        responses[status] = {
            "model": ErrorResponse,
            "description": HTTPStatus(status).phrase,
        }
    return responses
