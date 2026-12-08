"""Saved contexts: a user's named selection of documents and passages (US-18, REQ-CTX-1..5,
ADR-0017).

A context stores document IDs and chunk IDs only. Whether a selected document or passage is shown
or used for an answer is decided on every request from the owner's current repository scope
(ADR-0005), so a context never grants access and access changes never change the stored
selection. A passage goes away with its chunk when its document is processed again.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from intellidoc_platform.domain.documents import Chunk, Document
from intellidoc_platform.domain.errors import Conflict, InvalidValue, NotFound
from intellidoc_platform.domain.repositories import Repository
from intellidoc_platform.domain.users import Principal

CONTEXT_NAME_MAX_LENGTH = 100
CONTEXT_MAX_DOCUMENTS = 100
CONTEXT_MAX_PASSAGES = 100


def context_name(value: str) -> str:
    """A context name of 1-100 characters after removing surrounding whitespace (REQ-CTX-1)."""
    stripped = value.strip()
    if not 1 <= len(stripped) <= CONTEXT_NAME_MAX_LENGTH:
        raise InvalidValue(f"A context name has 1 to {CONTEXT_NAME_MAX_LENGTH} characters.")
    return stripped


@dataclass(frozen=True)
class Context:
    id: UUID
    owner_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    """Last change of the name or the selection."""


@dataclass(frozen=True)
class SelectedDocument:
    """A document of a context, with its repository, as stored; available or not."""

    document: Document
    repository: Repository
    added_at: datetime


@dataclass(frozen=True)
class SelectedPassage:
    """A single passage (a text chunk) of a context, with its document and repository, as
    stored; available or not (REQ-CTX-5)."""

    chunk: Chunk
    document: Document
    repository: Repository
    added_at: datetime


class ContextFull(Conflict):
    """A context already holds the maximum number of documents or passages (REQ-CTX-1,
    REQ-CTX-5)."""

    code = "context_full"

    def __init__(self, *, passages: bool = False) -> None:
        if passages:
            super().__init__(f"A context holds at most {CONTEXT_MAX_PASSAGES} passages.")
        else:
            super().__init__(f"A context holds at most {CONTEXT_MAX_DOCUMENTS} documents.")


def context_not_found() -> NotFound:
    return NotFound("The context does not exist.")


def require_owner(principal: Principal, context: Context | None) -> Context:
    """The context if the Principal owns it; for everybody else, Global Admins included, it does
    not exist (REQ-CTX-1)."""
    if context is None or context.owner_id != principal.user_id:
        raise context_not_found()
    return context


def passage_not_found() -> NotFound:
    return NotFound("The passage does not exist.")


def is_available(
    selected: SelectedDocument | SelectedPassage, accessible: Collection[UUID]
) -> bool:
    """Whether the owner may read a selected document, or a passage's document, now
    (REQ-CTX-3).

    ``accessible`` holds the active repositories the owner has a role in (Global Admin: all
    active repositories), read in the same request (ADR-0005).
    """
    return (
        selected.document.active
        and selected.repository.active
        and selected.repository.id in accessible
    )
