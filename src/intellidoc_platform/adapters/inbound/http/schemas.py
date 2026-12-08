"""Request and response bodies. Never include password hashes or token versions."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from intellidoc_platform.application.answers import AnswerResult
from intellidoc_platform.application.documents import DocumentView
from intellidoc_platform.application.repositories import RepositoryView
from intellidoc_platform.application.search import SearchResult
from intellidoc_platform.domain.answers import QUESTION_MAX_LENGTH, Source
from intellidoc_platform.domain.documents import ProcessingStatus
from intellidoc_platform.domain.repositories import REPOSITORY_NAME_MAX_LENGTH, Member, Role
from intellidoc_platform.domain.search import (
    FILTER_MAX_TERMS,
    QUERY_MAX_LENGTH,
    TERM_MAX_LENGTH,
    AllOf,
    AnyOf,
    Filter,
    Not,
    SearchHit,
    Term,
)
from intellidoc_platform.domain.users import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    USERNAME_MAX_LENGTH,
    USERNAME_MIN_LENGTH,
    User,
)

_USERNAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
_USERNAME_DESCRIPTION = (
    "ASCII letters, digits, '.', '_' and '-', starting with a letter or digit; "
    "unique case-insensitively"
)


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105  # not a secret
    expires_in: int = Field(description="Seconds until the token expires")


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=_USERNAME_PATTERN,
        description=_USERNAME_DESCRIPTION,
        examples=["frank"],
    )
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    is_global_admin: bool = False


class UserUpdate(BaseModel):
    """Fields that are left out stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(
        default=None,
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=_USERNAME_PATTERN,
        description=_USERNAME_DESCRIPTION,
    )
    is_global_admin: bool | None = None


class UserResponse(BaseModel):
    id: UUID
    username: str
    active: bool
    is_global_admin: bool

    @classmethod
    def from_user(cls, user: User) -> "UserResponse":
        return cls(
            id=user.id,
            username=user.username.value,
            active=user.active,
            is_global_admin=user.is_global_admin,
        )


class UserListResponse(BaseModel):
    items: list[UserResponse]
    total: int = Field(description="Number of users in all pages")
    offset: int
    limit: int


class RepositoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=REPOSITORY_NAME_MAX_LENGTH,
        description="Unique among active repositories, case-insensitively",
        examples=["Legal"],
    )


class RepositoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=REPOSITORY_NAME_MAX_LENGTH, examples=["Legal"])


class RepositoryResponse(BaseModel):
    id: UUID
    name: str
    role: Role = Field(
        description="The caller's role in the repository; a Global Admin acts as repo_admin"
    )

    @classmethod
    def from_view(cls, view: RepositoryView) -> "RepositoryResponse":
        return cls(id=view.repository.id, name=view.repository.name.value, role=view.role)


class RepositoryListResponse(BaseModel):
    items: list[RepositoryResponse]
    total: int = Field(description="Number of repositories in all pages")
    offset: int
    limit: int


class MemberRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role = Field(
        description="repo_admin can be assigned only by a Global Admin", examples=["reader"]
    )


class MemberResponse(BaseModel):
    user_id: UUID
    username: str
    user_active: bool = Field(description="Inactive users keep their role but cannot log in")
    role: Role

    @classmethod
    def from_member(cls, member: Member) -> "MemberResponse":
        return cls(
            user_id=member.user_id,
            username=member.username,
            user_active=member.user_active,
            role=member.role,
        )


class MemberListResponse(BaseModel):
    items: list[MemberResponse]
    total: int = Field(description="Number of members in all pages")
    offset: int
    limit: int


class UploaderResponse(BaseModel):
    id: UUID
    username: str


class DocumentResponse(BaseModel):
    id: UUID
    repository_id: UUID
    name: str = Field(description="The uploaded file name, without path components")
    size_bytes: int
    sha256: str = Field(description="SHA-256 checksum of the original, lowercase hexadecimal")
    uploader: UploaderResponse
    uploaded_at: datetime
    status: ProcessingStatus = Field(description="Processing status (REQ-ING-2)")

    @classmethod
    def from_view(cls, view: DocumentView) -> "DocumentResponse":
        document = view.document
        return cls(
            id=document.id,
            repository_id=document.repository_id,
            name=document.name,
            size_bytes=document.size_bytes,
            sha256=document.sha256,
            uploader=UploaderResponse(id=document.uploader_id, username=view.uploader_username),
            uploaded_at=document.uploaded_at,
            status=document.processing_status,
        )


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int = Field(description="Number of active documents in all pages")
    offset: int
    limit: int


DEFAULT_SEARCH_PAGE_SIZE = 10
MAX_SEARCH_PAGE_SIZE = 100


class TermFilter(BaseModel):
    """Documents with a chunk that contains the text as a phrase (stemmed or word for word)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["term"]
    text: str = Field(min_length=1, max_length=TERM_MAX_LENGTH, examples=["2024-117"])

    def to_domain(self) -> Filter:
        return Term(self.text)


class AndFilter(BaseModel):
    """Documents for which every operand holds."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["and"]
    operands: "list[SearchFilter]" = Field(min_length=1, max_length=FILTER_MAX_TERMS)

    def to_domain(self) -> Filter:
        return AllOf(tuple(operand.to_domain() for operand in self.operands))


class OrFilter(BaseModel):
    """Documents for which at least one operand holds."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["or"]
    operands: "list[SearchFilter]" = Field(min_length=1, max_length=FILTER_MAX_TERMS)

    def to_domain(self) -> Filter:
        return AnyOf(tuple(operand.to_domain() for operand in self.operands))


class NotFilter(BaseModel):
    """Documents for which the operand does not hold."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["not"]
    operand: "SearchFilter"

    def to_domain(self) -> Filter:
        return Not(self.operand.to_domain())


SearchFilter = Annotated[TermFilter | AndFilter | OrFilter | NotFilter, Field(discriminator="type")]

for _model in (AndFilter, OrFilter, NotFilter):
    _model.model_rebuild()


class SearchRequest(BaseModel):
    """A search over all repositories the Principal may search, or the listed ones."""

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=QUERY_MAX_LENGTH,
        description=(
            "Free text or an exact term, e.g. a contract number (REQ-SRCH-1); ranks the hits. "
            "May be left out if `filter` is given."
        ),
        examples=["2024-117"],
    )
    filter: SearchFilter | None = Field(
        default=None,
        description=(
            "Only documents for which this boolean expression holds are hits. Blocks of type "
            "`term`, `and`, `or` and `not`, nested up to 6 levels with at most 20 terms. A term "
            "holds for a document if one of its passages contains it as a phrase; `and` holds "
            "even if its terms are on different pages. Without `query`, the filter needs a term "
            "that is not negated, and the hits are ranked by how many of its terms the best "
            "passage contains."
        ),
        examples=[
            {
                "type": "and",
                "operands": [
                    {
                        "type": "or",
                        "operands": [
                            {"type": "term", "text": "Rechnung"},
                            {"type": "term", "text": "invoice"},
                        ],
                    },
                    {"type": "term", "text": "2024-117"},
                    {"type": "not", "operand": {"type": "term", "text": "Entwurf"}},
                ],
            }
        ],
    )
    repository_ids: list[UUID] | None = Field(
        default=None,
        max_length=1000,
        description=(
            "Restrict the search to these repositories; 404 if the Principal has no role in one "
            "of them. Left out: all repositories the Principal may search."
        ),
    )
    offset: int = Field(default=0, ge=0, description="Number of hits to skip")
    limit: int = Field(
        default=DEFAULT_SEARCH_PAGE_SIZE, ge=1, le=MAX_SEARCH_PAGE_SIZE, description="Page size"
    )

    @model_validator(mode="after")
    def _query_or_filter(self) -> Self:
        if self.query is None and self.filter is None:
            raise ValueError("Give a query, a filter or both.")
        return self


class SearchHitResponse(BaseModel):
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int = Field(description="Page of the best-matching passage (1-based)")
    excerpt: str = Field(description="Text around the match in the best-matching passage")
    score: float = Field(description="Relevance; hits are ordered by it, descending")

    @classmethod
    def from_hit(cls, hit: SearchHit) -> "SearchHitResponse":
        return cls(
            document_id=hit.document_id,
            document_name=hit.document_name,
            repository_id=hit.repository_id,
            repository_name=hit.repository_name,
            page=hit.page,
            excerpt=hit.excerpt,
            score=hit.score,
        )


class SearchResponse(BaseModel):
    items: list[SearchHitResponse] = Field(description="One hit per document (REQ-SRCH-3)")
    total: int = Field(description="Number of hits in all pages")
    offset: int
    limit: int
    semantic: bool = Field(
        description=(
            "false if the query could not be embedded: the hits then come from keyword and "
            "exact-term matching only and can miss paraphrases (ADR-0009); also false for a "
            "search by filter only"
        )
    )

    @classmethod
    def from_result(cls, result: SearchResult) -> "SearchResponse":
        return cls(
            items=[SearchHitResponse.from_hit(hit) for hit in result.hits],
            total=result.total,
            offset=result.offset,
            limit=result.limit,
            semantic=result.semantic,
        )


class AnswerRequest(BaseModel):
    """A question about the documents of all repositories the Principal may search, or of the
    listed ones."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1,
        max_length=QUESTION_MAX_LENGTH,
        description="The question in natural language (REQ-ANS-1)",
        examples=["Wie lang ist die Kündigungsfrist im Rahmenvertrag?"],
    )
    repository_ids: list[UUID] | None = Field(
        default=None,
        max_length=1000,
        description=(
            "Answer only from these repositories; 404 if the Principal has no role in one of "
            "them. Left out: all repositories the Principal may search."
        ),
    )


class AnswerSourceResponse(BaseModel):
    number: int = Field(description="The passage's number n, cited in the answer as [n]")
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int = Field(description="Page of the passage (1-based)")
    cited: bool = Field(description="Whether the answer cites this passage")

    @classmethod
    def from_source(cls, source: Source) -> "AnswerSourceResponse":
        return cls(
            number=source.number,
            document_id=source.document_id,
            document_name=source.document_name,
            repository_id=source.repository_id,
            repository_name=source.repository_name,
            page=source.page,
            cited=source.cited,
        )


NO_ANSWER_MESSAGE = (
    "No answer is available: the documents you may search contain no relevant passage."
)


class AnswerResponse(BaseModel):
    answered: bool = Field(
        description=(
            "false if no answer is available because no relevant passage was found; then "
            "`answer` is null and `sources` is empty (REQ-ANS-4)"
        )
    )
    answer: str | None = Field(
        description="Generated only from the sources' passages, which it cites as [n]"
    )
    message: str | None = Field(
        default=None, description="Why no answer is available; null if `answered` is true"
    )
    sources: list[AnswerSourceResponse] = Field(
        description="Every passage the answer was generated from (REQ-ANS-2), in prompt order"
    )
    semantic: bool = Field(
        description=(
            "false if the question could not be embedded: only passages containing the "
            "question's exact terms were considered (ADR-0010)"
        )
    )

    @classmethod
    def from_result(cls, result: AnswerResult) -> "AnswerResponse":
        return cls(
            answered=result.answered,
            answer=result.answer,
            message=None if result.answered else NO_ANSWER_MESSAGE,
            sources=[AnswerSourceResponse.from_source(source) for source in result.sources],
            semantic=result.semantic,
        )
