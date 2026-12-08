"""Use cases of US-5 (upload), US-6 (list, metadata, download) and US-9 (deactivate).

Upload follows ADR-0012: the inbound adapter streams the file into a temporary file (size limit
and SHA-256), then ``upload`` validates it, puts the original into the object store and commits
the document row with its first outbox row in one transaction.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from intellidoc_platform.application.ports import (
    Clock,
    CommitOutcomeUnknown,
    ObjectNotFound,
    ObjectStore,
    PdfValidator,
    StoredObject,
    TransactionOutcome,
    TransactionStatus,
    UnitOfWork,
    UnitOfWorkFactory,
)
from intellidoc_platform.application.repositories import require_role
from intellidoc_platform.application.templates import require_available
from intellidoc_platform.domain.access import (
    document_not_found,
    ensure_can_deactivate_document,
    require_document_role,
)
from intellidoc_platform.domain.documents import (
    Document,
    OutboxJob,
    document_name,
    original_key,
)
from intellidoc_platform.domain.errors import (
    DocumentTooLarge,
    ServiceUnavailable,
    UnsupportedDocument,
)
from intellidoc_platform.domain.extraction import DEFAULT_TEMPLATE, Extraction, TemplateChoice
from intellidoc_platform.domain.repositories import Role
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)

PDF_CONTENT_TYPE = "application/pdf"
DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True)
class ReceivedFile:
    """An upload received into a temporary file by the inbound adapter.

    ``size_bytes`` and ``sha256`` were computed while the file was written.
    """

    path: Path
    client_name: str | None
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class DocumentView:
    """A document with its uploader's current username."""

    document: Document
    uploader_username: str


@dataclass(frozen=True)
class DocumentPage:
    items: list[DocumentView]
    total: int
    offset: int
    limit: int


@dataclass(frozen=True)
class Download:
    document: Document
    content: StoredObject


class UploadNotCompleted(ServiceUnavailable):
    """The upload's transaction did not commit, or its outcome is still unknown (ADR-0012)."""

    code = "upload_not_completed"

    def __init__(self) -> None:
        super().__init__("The upload could not be completed. Try again.")


class DocumentManagement:
    def __init__(
        self,
        unit_of_work: UnitOfWorkFactory,
        object_store: ObjectStore,
        pdf_validator: PdfValidator,
        transaction_status: TransactionStatus,
        clock: Clock,
        *,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._objects = object_store
        self._validator = pdf_validator
        self._transaction_status = transaction_status
        self._clock = clock
        self.max_upload_bytes = max_upload_bytes

    def ensure_can_upload(self, principal: Principal, repository_id: UUID) -> None:
        """Check the role before the body is read: 404 without a role, 403 for a Reader."""
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.CONTRIBUTOR)

    def upload(
        self,
        principal: Principal,
        repository_id: UUID,
        received: ReceivedFile,
        template: TemplateChoice = DEFAULT_TEMPLATE,
    ) -> DocumentView:
        """Store a received upload as a new ``pending`` document (REQ-DOC-1..3, REQ-DOC-8),
        with the chosen template, none, or the repository's default (REQ-EXT-5)."""
        if received.size_bytes > self.max_upload_bytes:
            raise DocumentTooLarge(self.max_upload_bytes)
        problem = self._validator.find_problem(received.path)
        if problem is not None:
            logger.info("Upload to repository %s rejected: %s", repository_id, problem)
            raise UnsupportedDocument()
        document = Document(
            id=uuid4(),
            repository_id=repository_id,
            uploader_id=principal.user_id,
            name=document_name(received.client_name),
            size_bytes=received.size_bytes,
            sha256=received.sha256,
            uploaded_at=self._clock.now(),
        )
        key = original_key(document.id)
        self._objects.put(key, received.path, content_type=PDF_CONTENT_TYPE)
        try:
            self._insert(principal, document, template)
        except CommitOutcomeUnknown as unknown:
            self._resolve_unknown_commit(unknown.transaction_id, key, document.id)
        except BaseException:
            self._delete_original(key, document.id)
            raise
        logger.info(
            "Document %s uploaded to repository %s by %s",
            document.id,
            repository_id,
            principal.user_id,
        )
        return DocumentView(document, principal.username)

    def _insert(self, principal: Principal, document: Document, choice: TemplateChoice) -> None:
        with self._unit_of_work() as uow:
            # The role is checked again: it may have been revoked while the file was received.
            repository, _ = require_role(uow, principal, document.repository_id, Role.CONTRIBUTOR)
            template_id = choice.template_id
            if template_id is not None:
                require_available(uow, repository.id, template_id)
            elif not choice.none and repository.default_template_id is not None:
                available = {t.id for t in uow.templates.list_available(repository.id)}
                if repository.default_template_id in available:
                    template_id = repository.default_template_id
            uow.documents.add(document)
            uow.outbox.add(OutboxJob(document.id, document.enqueue_generation))
            if template_id is not None:
                # Queued for extraction once the document is indexed (ADR-0019).
                uow.extractions.save(Extraction(document.id, template_id))
            uow.transaction_id()
            uow.commit()

    def _resolve_unknown_commit(self, transaction_id: str, key: str, document_id: UUID) -> None:
        """Decide from the transaction's status whether the upload succeeded (ADR-0012)."""
        outcome = self._transaction_status.outcome(transaction_id)
        logger.warning(
            "Commit outcome of the upload of document %s was unknown; status: %s",
            document_id,
            outcome.value,
        )
        if outcome is TransactionOutcome.COMMITTED:
            return
        if outcome is TransactionOutcome.ABORTED:
            self._delete_original(key, document_id)
        # In progress or unknown: the transaction may still commit, so the original stays.
        raise UploadNotCompleted()

    def _delete_original(self, key: str, document_id: UUID) -> None:
        """Delete the original of an upload that did not commit, as far as possible."""
        try:
            self._objects.delete(key)
        except Exception:
            logger.warning("Could not delete the original of uncommitted document %s", document_id)

    def list_page(
        self, principal: Principal, repository_id: UUID, *, offset: int, limit: int
    ) -> DocumentPage:
        """Active documents of a repository, for every member (REQ-DOC-4, AC-6.1)."""
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.READER)
            documents = uow.documents.list_active(repository_id, offset=offset, limit=limit)
            total = uow.documents.count_active(repository_id)
            usernames = uow.users.get_usernames({d.uploader_id for d in documents})
        items = [DocumentView(d, usernames.get(d.uploader_id, "")) for d in documents]
        return DocumentPage(items=items, total=total, offset=offset, limit=limit)

    def get(self, principal: Principal, document_id: UUID) -> DocumentView:
        """An active document's metadata, for every member (REQ-DOC-4)."""
        with self._unit_of_work() as uow:
            document = self._require(uow, principal, document_id, Role.READER)
            usernames = uow.users.get_usernames([document.uploader_id])
        return DocumentView(document, usernames.get(document.uploader_id, ""))

    def open_original(self, principal: Principal, document_id: UUID) -> Download:
        """Start streaming an active document's original, for every member (REQ-DOC-5).

        Access is checked before the object store is read, so a Principal without a role gets
        404 before the first byte (ADR-0012).
        """
        with self._unit_of_work() as uow:
            document = self._require(uow, principal, document_id, Role.READER)
        try:
            content = self._objects.get(original_key(document.id))
        except ObjectNotFound:
            logger.error("The original of document %s is missing", document.id)
            raise
        return Download(document, content)

    def deactivate(self, principal: Principal, document_id: UUID) -> None:
        """Soft-delete a document; original and metadata stay (REQ-DOC-6, REQ-DOC-7)."""
        with self._unit_of_work() as uow:
            document = uow.documents.get(document_id)
            role = self._role(uow, principal, document, Role.READER)
            assert document is not None  # noqa: S101  # _role raised otherwise
            ensure_can_deactivate_document(principal, role, document)
            if not uow.documents.deactivate(document_id):
                # Deactivated concurrently (diagrams/sequence.md §10).
                raise document_not_found()
            uow.commit()
        logger.info("Document %s deactivated by %s", document_id, principal.user_id)

    def _require(
        self, uow: UnitOfWork, principal: Principal, document_id: UUID, needed: Role
    ) -> Document:
        document = uow.documents.get(document_id)
        self._role(uow, principal, document, needed)
        assert document is not None  # noqa: S101  # _role raised otherwise
        return document

    @staticmethod
    def _role(
        uow: UnitOfWork, principal: Principal, document: Document | None, needed: Role
    ) -> Role:
        if document is None or not document.active:
            raise document_not_found()
        repository = uow.repositories.get(document.repository_id)
        membership = uow.memberships.get_role(document.repository_id, principal.user_id)
        return require_document_role(principal, document, repository, membership, needed)
