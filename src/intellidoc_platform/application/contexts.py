"""Use cases of US-18: saved contexts and questions about them (REQ-CTX-1..5, ADR-0017).

A context is read and changed only by its owner. Its documents and passages are shown and used
for answers only while the owner may read their documents, decided from the repository scope read
in the same request (ADR-0005). A question about a context goes through ``QuestionAnswering``
with the context's available documents and passages as the search filter, so retrieval,
relevance rule and prompt are those of ``/answers`` (ADR-0010), follow-up questions and streaming
included (ADR-0020).
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID, uuid4

from intellidoc_platform.application.answers import (
    AnswerEvent,
    AnswerFinished,
    AnswerResult,
    QuestionAnswering,
)
from intellidoc_platform.application.ports import Clock, UnitOfWork, UnitOfWorkFactory
from intellidoc_platform.domain.access import document_not_found, require_document_role
from intellidoc_platform.domain.answers import Turn, conversation, question_text
from intellidoc_platform.domain.contexts import (
    CONTEXT_MAX_DOCUMENTS,
    CONTEXT_MAX_PASSAGES,
    Context,
    ContextFull,
    context_name,
    is_available,
    passage_not_found,
    require_owner,
)
from intellidoc_platform.domain.documents import ChunkKind, Document
from intellidoc_platform.domain.errors import NotFound
from intellidoc_platform.domain.repositories import Role
from intellidoc_platform.domain.search import SearchFilter
from intellidoc_platform.domain.users import Principal


@dataclass(frozen=True)
class SelectedDocumentView:
    """An available document of a context, with what the client shows of it."""

    document: Document
    repository_name: str
    uploader_username: str
    added_at: datetime


@dataclass(frozen=True)
class SelectedPassageView:
    """An available passage of a context, with its document and page (REQ-CTX-5)."""

    chunk_id: UUID
    document: Document
    repository_name: str
    page: int
    text: str
    added_at: datetime


@dataclass(frozen=True)
class ContextView:
    context: Context
    documents: list[SelectedDocumentView]
    """The selected documents the owner may read now, in the order they were added."""
    unavailable: int
    """Selected documents and passages the owner may not read now; not named (REQ-CTX-3)."""
    passages: list[SelectedPassageView] = field(default_factory=list)
    """The selected passages of documents the owner may read now, in the order they were
    added."""

    @property
    def selection(self) -> SearchFilter | None:
        """The filter of a question about the context, a selection the owner chose (ADR-0017,
        rule 10); ``None`` if nothing is available."""
        documents = frozenset(v.document.id for v in self.documents)
        if not self.passages:
            return SearchFilter(document_ids=documents, chosen=True) if documents else None
        return SearchFilter(
            document_ids=documents,
            chunk_ids=frozenset(p.chunk_id for p in self.passages),
            chosen=True,
        )


@dataclass(frozen=True)
class ContextSummary:
    context: Context
    document_count: int
    """Selected documents, available or not."""
    passage_count: int = 0
    """Selected passages, available or not."""


@dataclass(frozen=True)
class ContextPage:
    items: list[ContextSummary]
    total: int
    offset: int
    limit: int


class ContextManagement:
    def __init__(
        self, unit_of_work: UnitOfWorkFactory, clock: Clock, answers: QuestionAnswering
    ) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock
        self._answers = answers

    def create(
        self, principal: Principal, name: str, document_ids: Sequence[UUID] = ()
    ) -> ContextView:
        """A new context of the Principal, optionally with documents (REQ-CTX-1, REQ-CTX-2).

        Every listed document must be readable now, otherwise ``NotFound`` and nothing is
        created; duplicates count once.
        """
        validated = context_name(name)
        ids = list(dict.fromkeys(document_ids))
        if len(ids) > CONTEXT_MAX_DOCUMENTS:
            raise ContextFull()
        now = self._clock.now()
        context = Context(
            id=uuid4(), owner_id=principal.user_id, name=validated, created_at=now, updated_at=now
        )
        with self._unit_of_work() as uow:
            for document_id in ids:
                _require_readable(uow, principal, document_id)
            uow.contexts.add(context)
            for document_id in ids:
                uow.contexts.add_document(context.id, document_id, now)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def list_page(self, principal: Principal, *, offset: int, limit: int) -> ContextPage:
        """The Principal's own contexts, most recently changed first (REQ-CTX-1)."""
        with self._unit_of_work() as uow:
            contexts = uow.contexts.list_for_owner(principal.user_id, offset=offset, limit=limit)
            total = uow.contexts.count_for_owner(principal.user_id)
            counts = uow.contexts.count_documents([c.id for c in contexts])
            passages = uow.contexts.count_passages([c.id for c in contexts])
        return ContextPage(
            items=[ContextSummary(c, counts.get(c.id, 0), passages.get(c.id, 0)) for c in contexts],
            total=total,
            offset=offset,
            limit=limit,
        )

    def get(self, principal: Principal, context_id: UUID) -> ContextView:
        """The context with the documents the owner may read now (REQ-CTX-3)."""
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id))
            return _view(uow, principal, context)

    def rename(self, principal: Principal, context_id: UUID, name: str) -> ContextView:
        validated = context_name(name)
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id, for_update=True))
            context = replace(context, name=validated, updated_at=self._clock.now())
            uow.contexts.update(context)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def delete(self, principal: Principal, context_id: UUID) -> None:
        """Delete the context physically; the documents are not affected (REQ-CTX-1)."""
        with self._unit_of_work() as uow:
            require_owner(principal, uow.contexts.get(context_id, for_update=True))
            uow.contexts.delete(context_id)
            uow.commit()

    def add_document(
        self, principal: Principal, context_id: UUID, document_id: UUID
    ) -> ContextView:
        """Select a document the owner may read now; idempotent (REQ-CTX-2).

        ``NotFound`` if the owner may not read it; ``ContextFull`` if the context holds the
        maximum number of documents already.
        """
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id, for_update=True))
            _require_readable(uow, principal, document_id)
            selected = uow.contexts.list_documents(context.id)
            if all(s.document.id != document_id for s in selected):
                if len(selected) >= CONTEXT_MAX_DOCUMENTS:
                    raise ContextFull()
                now = self._clock.now()
                uow.contexts.add_document(context.id, document_id, now)
                context = replace(context, updated_at=now)
                uow.contexts.update(context)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def remove_document(
        self, principal: Principal, context_id: UUID, document_id: UUID
    ) -> ContextView:
        """Remove a document from the selection; does nothing if it is not selected."""
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id, for_update=True))
            if any(s.document.id == document_id for s in uow.contexts.list_documents(context.id)):
                uow.contexts.remove_document(context.id, document_id)
                context = replace(context, updated_at=self._clock.now())
                uow.contexts.update(context)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def add_passage(self, principal: Principal, context_id: UUID, chunk_id: UUID) -> ContextView:
        """Select a single passage of a document the owner may read now; idempotent
        (REQ-CTX-5).

        ``NotFound`` if the chunk does not exist, is not a text chunk or the owner may not read
        its document; ``ContextFull`` if the context holds the maximum number of passages.
        """
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id, for_update=True))
            chunk = uow.chunks.get(chunk_id)
            if chunk is None or chunk.kind is not ChunkKind.TEXT:
                raise passage_not_found()
            try:
                _require_readable(uow, principal, chunk.document_id)
            except NotFound:
                # A passage of an unreadable document looks like an unknown one.
                raise passage_not_found() from None
            selected = uow.contexts.list_passages(context.id)
            if all(s.chunk.id != chunk_id for s in selected):
                if len(selected) >= CONTEXT_MAX_PASSAGES:
                    raise ContextFull(passages=True)
                now = self._clock.now()
                uow.contexts.add_passage(context.id, chunk_id, now)
                context = replace(context, updated_at=now)
                uow.contexts.update(context)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def remove_passage(self, principal: Principal, context_id: UUID, chunk_id: UUID) -> ContextView:
        """Remove a passage from the selection; does nothing if it is not selected."""
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id, for_update=True))
            if any(s.chunk.id == chunk_id for s in uow.contexts.list_passages(context.id)):
                uow.contexts.remove_passage(context.id, chunk_id)
                context = replace(context, updated_at=self._clock.now())
                uow.contexts.update(context)
            view = _view(uow, principal, context)
            uow.commit()
        return view

    def ask(
        self,
        principal: Principal,
        context_id: UUID,
        question: str,
        history: Sequence[Turn] = (),
    ) -> AnswerResult:
        """An answer from the context's documents and passages the owner may search now
        (REQ-CTX-4, REQ-CTX-5), optionally a follow-up question (REQ-ANS-6).

        Without such a document or passage no answer is available, without retrieval or a model
        call. The search scope is read again by the answer use case, and the index applies it
        together with the selection filter, so a role revoked in between still takes effect
        (ADR-0005, ADR-0017).
        """
        selection = self._selection(principal, context_id, question, history)
        if selection is None:
            return AnswerResult(answer=None, sources=[], semantic=True)
        return self._answers.answer(principal, question, filters=selection, history=history)

    def ask_stream(
        self,
        principal: Principal,
        context_id: UUID,
        question: str,
        history: Sequence[Turn] = (),
    ) -> Iterator[AnswerEvent]:
        """The answer of ``ask`` as the events of ``QuestionAnswering.stream`` (ADR-0020)."""
        selection = self._selection(principal, context_id, question, history)
        if selection is None:
            yield AnswerFinished(AnswerResult(answer=None, sources=[], semantic=True))
            return
        yield from self._answers.stream(principal, question, filters=selection, history=history)

    def _selection(
        self, principal: Principal, context_id: UUID, question: str, history: Sequence[Turn]
    ) -> SearchFilter | None:
        question_text(question)
        conversation(history)
        with self._unit_of_work() as uow:
            context = require_owner(principal, uow.contexts.get(context_id))
            view = _view(uow, principal, context)
        return view.selection


def _require_readable(uow: UnitOfWork, principal: Principal, document_id: UUID) -> None:
    """Reader role in the active repository of an active document, otherwise ``NotFound``."""
    document = uow.documents.get(document_id)
    if document is None or not document.active:
        raise document_not_found()
    repository = uow.repositories.get(document.repository_id)
    membership = uow.memberships.get_role(document.repository_id, principal.user_id)
    require_document_role(principal, document, repository, membership, Role.READER)


def _view(uow: UnitOfWork, principal: Principal, context: Context) -> ContextView:
    selected = uow.contexts.list_documents(context.id)
    passages = uow.contexts.list_passages(context.id)
    accessible = set(
        uow.repositories.accessible_ids(principal.user_id, all_active=principal.is_global_admin)
    )
    available = [s for s in selected if is_available(s, accessible)]
    available_passages = [s for s in passages if is_available(s, accessible)]
    usernames = uow.users.get_usernames({s.document.uploader_id for s in available})
    return ContextView(
        context=context,
        documents=[
            SelectedDocumentView(
                document=s.document,
                repository_name=s.repository.name.value,
                uploader_username=usernames.get(s.document.uploader_id, ""),
                added_at=s.added_at,
            )
            for s in available
        ],
        unavailable=len(selected) - len(available) + len(passages) - len(available_passages),
        passages=[
            SelectedPassageView(
                chunk_id=s.chunk.id,
                document=s.document,
                repository_name=s.repository.name.value,
                page=s.chunk.page,
                text=s.chunk.text,
                added_at=s.added_at,
            )
            for s in available_passages
        ],
    )
