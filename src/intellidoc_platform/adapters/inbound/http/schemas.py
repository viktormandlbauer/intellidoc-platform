"""Request and response bodies. Never include password hashes or token versions."""

from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from intellidoc_platform.application.answers import AnswerResult
from intellidoc_platform.application.contexts import (
    ContextPage,
    ContextSummary,
    ContextView,
    SelectedDocumentView,
    SelectedPassageView,
)
from intellidoc_platform.application.documents import DocumentView
from intellidoc_platform.application.extraction import DocumentFieldsView
from intellidoc_platform.application.maps import PassageMap
from intellidoc_platform.application.providers import ProviderConnection, ProviderState
from intellidoc_platform.application.repositories import RepositoryView
from intellidoc_platform.application.search import (
    FieldKey,
    FieldQuery,
    FieldRequest,
    FieldSort,
    SearchResult,
)
from intellidoc_platform.application.templates import RepositoryTemplates
from intellidoc_platform.domain.answers import (
    HISTORY_ANSWER_MAX_LENGTH,
    HISTORY_MAX_TURNS,
    QUESTION_MAX_LENGTH,
    Source,
    Turn,
)
from intellidoc_platform.domain.contexts import CONTEXT_MAX_DOCUMENTS, CONTEXT_NAME_MAX_LENGTH
from intellidoc_platform.domain.documents import ProcessingStatus, TextSearchConfig
from intellidoc_platform.domain.extraction import (
    CHOICE_MAX_LENGTH,
    FIELD_INSTRUCTION_MAX_LENGTH,
    FIELD_LABEL_MAX_LENGTH,
    FIELD_MAX_CHOICES,
    TEMPLATE_DESCRIPTION_MAX_LENGTH,
    TEMPLATE_MAX_FIELDS,
    TEMPLATE_NAME_MAX_LENGTH,
    TEXT_VALUE_MAX_LENGTH,
    ExtractionStatus,
    FieldValue,
    Template,
    TemplateField,
    format_value,
    template_field,
)
from intellidoc_platform.domain.fields import FieldType
from intellidoc_platform.domain.maps import map_excerpt
from intellidoc_platform.domain.providers import ModelProvider
from intellidoc_platform.domain.repositories import REPOSITORY_NAME_MAX_LENGTH, Member, Role
from intellidoc_platform.domain.search import (
    ANY_OF_MAX,
    FIELD_CONDITIONS_MAX,
    FIELD_FACETS_MAX,
    FILTER_IDS_MAX,
    FILTER_MAX_TERMS,
    NAME_FILTER_MAX_LENGTH,
    NO_FILTER,
    QUERY_MAX_LENGTH,
    TERM_MAX_LENGTH,
    AllOf,
    AnyOf,
    FacetValue,
    FieldFacet,
    FieldOperator,
    Filter,
    HitField,
    MatchKind,
    Not,
    SearchFilter,
    SearchHit,
    Term,
    name_filter,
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
    answer_provider: ModelProvider | None = Field(
        default=None,
        description="The provider that generates answers (REQ-ANS-5); null if the setting "
        "cannot be read",
    )
    extraction_provider: ModelProvider | None = Field(
        default=None,
        description="The provider that extracts template fields (REQ-EXT-10); null if the "
        "setting cannot be read",
    )


class ProviderConnectionResponse(BaseModel):
    model: str
    host: str = Field(description="Host name of the provider's API, e.g. api.scaleway.ai")

    @classmethod
    def from_connection(cls, connection: ProviderConnection) -> "ProviderConnectionResponse":
        return cls(model=connection.model, host=connection.host)


class ProviderResponse(BaseModel):
    provider: ModelProvider = Field(description="The provider used for this purpose")
    updated_by: UUID | None = Field(
        description="The Global Admin who changed it last; null for the installation default"
    )
    updated_at: AwareDatetime
    local: ProviderConnectionResponse | None = Field(
        description="The local answer model; null if the operator left it out"
    )
    external: ProviderConnectionResponse | None = Field(
        description="The external provider's connection; null if the operator configured none, "
        "then it cannot be enabled"
    )

    @classmethod
    def from_state(cls, state: ProviderState) -> "ProviderResponse":
        local = state.connections.get(ModelProvider.LOCAL)
        external = state.connections.get(ModelProvider.EXTERNAL)
        return cls(
            provider=state.provider,
            updated_by=state.updated_by,
            updated_at=state.updated_at,
            local=ProviderConnectionResponse.from_connection(local) if local else None,
            external=ProviderConnectionResponse.from_connection(external) if external else None,
        )


class ProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: ModelProvider = Field(
        description="external sends the text of this purpose to the external provider; local "
        "keeps it on the server"
    )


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
    default_template_id: UUID | None = Field(
        default=None, description="Template of uploads that choose none explicitly (REQ-EXT-5)"
    )

    @classmethod
    def from_view(cls, view: RepositoryView) -> "RepositoryResponse":
        return cls(
            id=view.repository.id,
            name=view.repository.name.value,
            role=view.role,
            default_template_id=view.repository.default_template_id,
        )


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


_FIELD_KEY = Field(
    min_length=1,
    max_length=40,
    pattern=r"^[a-z][a-z0-9_]*$",
    description="Lowercase letter, then lowercase letters, digits or underscores",
    examples=["invoice_number"],
)

_VALUE_DESCRIPTION = (
    "The value as text: numbers with a decimal point and without exponent, dates as YYYY-MM-DD"
)


class TemplateFieldBody(BaseModel):
    """One field of a template (REQ-EXT-1). Key and type of a field cannot be changed."""

    model_config = ConfigDict(extra="forbid")

    key: str = _FIELD_KEY
    label: str = Field(min_length=1, max_length=FIELD_LABEL_MAX_LENGTH, examples=["Invoice number"])
    type: FieldType
    choices: list[str] = Field(
        default_factory=list,
        max_length=FIELD_MAX_CHOICES,
        description=(
            f"Only and always for `choice` fields: 1 to {FIELD_MAX_CHOICES} values of up to "
            f"{CHOICE_MAX_LENGTH} characters, distinct case-insensitively; none can be removed "
            "later"
        ),
    )
    instruction: str | None = Field(
        default=None,
        max_length=FIELD_INSTRUCTION_MAX_LENGTH,
        description="A hint for the model, e.g. where the value usually is",
        examples=["The total including VAT"],
    )

    def to_domain(self) -> TemplateField:
        return template_field(
            self.key,
            self.label,
            self.type,
            choices=self.choices,
            instruction=self.instruction,
        )


class TemplateBody(BaseModel):
    """A template as created or changed; a change replaces name, description and fields."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=TEMPLATE_NAME_MAX_LENGTH,
        description="Unique among the active templates of its scope, case-insensitively",
        examples=["Invoice"],
    )
    description: str | None = Field(default=None, max_length=TEMPLATE_DESCRIPTION_MAX_LENGTH)
    fields: list[TemplateFieldBody] = Field(
        min_length=1,
        max_length=TEMPLATE_MAX_FIELDS,
        description="Keys are unique; a field left out of a change loses its values",
    )

    def field_specs(self) -> list[TemplateField]:
        return [f.to_domain() for f in self.fields]


class TemplateFieldResponse(BaseModel):
    key: str
    label: str
    type: FieldType
    choices: list[str]
    instruction: str | None

    @classmethod
    def from_field(cls, spec: TemplateField) -> "TemplateFieldResponse":
        return cls(
            key=spec.key,
            label=spec.label,
            type=spec.type,
            choices=list(spec.choices),
            instruction=spec.instruction,
        )


class TemplateResponse(BaseModel):
    id: UUID
    repository_id: UUID | None = Field(description="null for a global template")
    name: str
    description: str | None
    fields: list[TemplateFieldResponse]
    version: int = Field(description="Increases with every change")
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_template(cls, template: Template) -> "TemplateResponse":
        return cls(
            id=template.id,
            repository_id=template.repository_id,
            name=template.name,
            description=template.description,
            fields=[TemplateFieldResponse.from_field(f) for f in template.fields],
            version=template.version,
            active=template.active,
            created_at=template.created_at,
            updated_at=template.updated_at,
        )


class TemplateListResponse(BaseModel):
    items: list[TemplateResponse] = Field(description="Ordered by name")


class RepositoryTemplatesResponse(BaseModel):
    items: list[TemplateResponse] = Field(
        description=(
            "Templates that can be chosen in the repository: its own and the enabled global "
            "ones (REQ-EXT-3)"
        )
    )
    default_template_id: UUID | None
    enabled_global_template_ids: list[UUID]

    @classmethod
    def from_view(cls, view: RepositoryTemplates) -> "RepositoryTemplatesResponse":
        return cls(
            items=[TemplateResponse.from_template(a.template) for a in view.available],
            default_template_id=view.default_template_id,
            enabled_global_template_ids=sorted(view.enabled_global_ids),
        )


class DefaultTemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: UUID | None = Field(
        description="A template available in the repository; null clears the default"
    )


class DocumentTemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: UUID | None = Field(
        description=(
            "A template available in the document's repository; null removes the template and "
            "the document's values"
        )
    )


class FieldValueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | int | float = Field(
        description=(
            f"Text of up to {TEXT_VALUE_MAX_LENGTH} characters, a number, a date (YYYY-MM-DD) "
            "or one of the field's choices"
        ),
        examples=["2024-117"],
    )


class FieldValueResponse(BaseModel):
    key: str
    label: str
    type: FieldType
    value: str = Field(description=_VALUE_DESCRIPTION)
    page: int | None = Field(description="Page the value was found on, if the model named one")
    manual: bool = Field(description="Set by a user; kept when the document is extracted again")
    source_text: str | None = Field(
        description=(
            "The value as it is written on its page, for highlighting it in the document; "
            "none for manual values and values whose text the model did not quote exactly"
        ),
        examples=["1.190,00 €"],
    )

    @classmethod
    def from_value(cls, value: FieldValue, label: str) -> "FieldValueResponse":
        return cls(
            key=value.key,
            label=label,
            type=value.type,
            value=format_value(value.value),
            page=value.page,
            manual=value.manual,
            source_text=value.source_text,
        )


class TemplateRefResponse(BaseModel):
    id: UUID
    name: str
    version: int
    active: bool


class DocumentFieldsResponse(BaseModel):
    """A document's template, extraction state and values (REQ-EXT-8)."""

    document_id: UUID
    template: TemplateRefResponse | None = Field(description="null if the document has none")
    status: ExtractionStatus | None = Field(description="null without a template")
    template_version: int | None = Field(
        description="Version of the template the values were last extracted with"
    )
    error_message: str | None = Field(description="Why the last extraction failed")
    extracted_at: datetime | None
    outdated: bool = Field(
        description="The template changed since the last extraction; restart to apply it"
    )
    values: list[FieldValueResponse] = Field(description="In the order of the template's fields")

    @classmethod
    def from_view(cls, view: DocumentFieldsView) -> "DocumentFieldsResponse":
        template = view.template
        extraction = view.extraction
        return cls(
            document_id=view.document_id,
            template=None
            if template is None
            else TemplateRefResponse(
                id=template.id,
                name=template.name,
                version=template.version,
                active=template.active,
            ),
            status=None if extraction is None else extraction.status,
            template_version=None if extraction is None else extraction.template_version,
            error_message=None if extraction is None else extraction.error_message,
            extracted_at=None if extraction is None else extraction.extracted_at,
            outdated=view.outdated,
            values=[FieldValueResponse.from_value(v.value, v.label) for v in view.values],
        )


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
    operands: "list[BooleanFilter]" = Field(min_length=1, max_length=FILTER_MAX_TERMS)

    def to_domain(self) -> Filter:
        return AllOf(tuple(operand.to_domain() for operand in self.operands))


class OrFilter(BaseModel):
    """Documents for which at least one operand holds."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["or"]
    operands: "list[BooleanFilter]" = Field(min_length=1, max_length=FILTER_MAX_TERMS)

    def to_domain(self) -> Filter:
        return AnyOf(tuple(operand.to_domain() for operand in self.operands))


class NotFilter(BaseModel):
    """Documents for which the operand does not hold."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["not"]
    operand: "BooleanFilter"

    def to_domain(self) -> Filter:
        return Not(self.operand.to_domain())


BooleanFilter = Annotated[
    TermFilter | AndFilter | OrFilter | NotFilter, Field(discriminator="type")
]

for _model in (AndFilter, OrFilter, NotFilter):
    _model.model_rebuild()


class SearchFilters(BaseModel):
    """Conditions that narrow a search or the passages of an answer; all must hold (REQ-SRCH-7,
    REQ-SRCH-8). Filtered-out documents count nowhere: not in hits, totals or facets."""

    model_config = ConfigDict(extra="forbid")

    document_ids: list[UUID] | None = Field(
        default=None,
        max_length=FILTER_IDS_MAX,
        description="Only these documents; one the caller cannot search matches nothing",
    )
    uploader_ids: list[UUID] | None = Field(
        default=None,
        max_length=FILTER_IDS_MAX,
        description="Only documents uploaded by these users",
    )
    name: str | None = Field(
        default=None,
        max_length=NAME_FILTER_MAX_LENGTH,
        description="Only documents whose name contains this text, case-insensitively",
        examples=["Rahmenvertrag"],
    )
    uploaded_from: AwareDatetime | None = Field(
        default=None, description="Only documents uploaded at or after this time"
    )
    uploaded_before: AwareDatetime | None = Field(
        default=None, description="Only documents uploaded before this time"
    )
    match: list[MatchKind] = Field(
        default_factory=lambda: list(MatchKind),
        min_length=1,
        description=(
            "Kinds of match to run: `keyword` (full text), `exact` (exact term or phrase), "
            "`semantic` (meaning). Default: all"
        ),
    )
    min_similarity: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum cosine similarity of a semantic match; applies only if it is above the "
            "configured minimum"
        ),
    )

    def to_filter(self) -> SearchFilter:
        return SearchFilter(
            document_ids=None if self.document_ids is None else frozenset(self.document_ids),
            uploader_ids=None if self.uploader_ids is None else frozenset(self.uploader_ids),
            name_contains=name_filter(self.name),
            uploaded_from=self.uploaded_from,
            uploaded_before=self.uploaded_before,
            match=frozenset(self.match),
            min_similarity=self.min_similarity,
        )


def search_filter(filters: SearchFilters | None) -> SearchFilter:
    return NO_FILTER if filters is None else filters.to_filter()


class FieldKeyBody(BaseModel):
    """A field of a template the caller may read."""

    model_config = ConfigDict(extra="forbid")

    template_id: UUID
    key: str = _FIELD_KEY

    def to_key(self) -> FieldKey:
        return FieldKey(self.template_id, self.key)


class FieldConditionBody(FieldKeyBody):
    """Holds for documents whose value of the field satisfies the operator (REQ-SRCH-10).

    Operators by type: text `equals` (case-insensitive), `contains`, `has_value`; number and
    date `equals`, `at_least`, `below`, `has_value`; choice `equals`, `any_of`, `has_value`.
    `has_value` takes no value, `any_of` one or more, the others exactly one."""

    operator: FieldOperator
    values: list[str | int | float] = Field(
        default_factory=list,
        max_length=ANY_OF_MAX,
        description="Numbers as JSON numbers or text, dates as YYYY-MM-DD",
        examples=[["1000"]],
    )

    def to_query(self) -> FieldQuery:
        return FieldQuery(self.to_key(), self.operator, tuple(self.values))


class FieldSortBody(FieldKeyBody):
    descending: bool = False


def search_fields(
    conditions: list[FieldConditionBody] | None,
    facets: list[FieldKeyBody] | None,
    order: FieldSortBody | None,
) -> FieldRequest:
    return FieldRequest(
        conditions=tuple(c.to_query() for c in conditions or ()),
        facets=tuple(f.to_key() for f in facets or ()),
        order=None if order is None else FieldSort(order.to_key(), order.descending),
    )


class SearchRequest(BaseModel):
    """A search over all repositories the Principal may search, or the listed ones."""

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=QUERY_MAX_LENGTH,
        description=(
            "Free text or an exact term, e.g. a contract number (REQ-SRCH-1); ranks the hits. "
            "May be left out if `filter` or `fields` is given."
        ),
        examples=["2024-117"],
    )
    filter: BooleanFilter | None = Field(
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
    filters: SearchFilters | None = Field(
        default=None, description="Narrow the search further (US-17)"
    )
    fields: list[FieldConditionBody] | None = Field(
        default=None,
        max_length=FIELD_CONDITIONS_MAX,
        description=(
            "Only documents whose extracted values satisfy every condition (REQ-SRCH-10). A "
            "field of a template the caller cannot read matches nothing; an unknown key is 422. "
            "Without `query` and `filter`, the hits are the matching documents, newest first."
        ),
    )
    field_facets: list[FieldKeyBody] | None = Field(
        default=None,
        max_length=FIELD_FACETS_MAX,
        description="Count the hits per value of these text or choice fields (REQ-SRCH-11)",
    )
    order: FieldSortBody | None = Field(
        default=None,
        description=(
            "Order the hits by this field's value instead of relevance; hits without a value "
            "come last (REQ-SRCH-12)"
        ),
    )
    offset: int = Field(default=0, ge=0, description="Number of hits to skip")
    limit: int = Field(
        default=DEFAULT_SEARCH_PAGE_SIZE, ge=1, le=MAX_SEARCH_PAGE_SIZE, description="Page size"
    )

    @model_validator(mode="after")
    def _query_or_filter(self) -> Self:
        if self.query is None and self.filter is None and not self.fields:
            raise ValueError("Give a query, a filter, field conditions or a combination.")
        return self

    def field_request(self) -> FieldRequest:
        return search_fields(self.fields, self.field_facets, self.order)


class SearchHitResponse(BaseModel):
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int = Field(description="Page of the best-matching passage (1-based)")
    excerpt: str = Field(description="Text around the match in the best-matching passage")
    score: float = Field(
        description="Relevance; hits are ordered by it, descending, unless `order` is given"
    )
    uploader: UploaderResponse
    uploaded_at: datetime
    template_name: str | None = Field(description="The document's template, if it has one")
    fields: list["HitFieldResponse"] = Field(
        description="The document's extracted values, in template order (REQ-SRCH-13)"
    )
    passage_id: UUID | None = Field(
        default=None,
        description=(
            "The best-matching passage, which a context can select on its own (REQ-CTX-5); "
            "null if the best match is the document's extracted values"
        ),
    )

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
            uploader=UploaderResponse(id=hit.uploader_id, username=hit.uploader_username),
            uploaded_at=hit.uploaded_at,
            template_name=hit.template_name,
            fields=[HitFieldResponse.from_field(f) for f in hit.fields],
            passage_id=hit.passage_id,
        )


class HitFieldResponse(BaseModel):
    key: str
    label: str
    type: FieldType
    value: str = Field(description=_VALUE_DESCRIPTION)

    @classmethod
    def from_field(cls, value: HitField) -> "HitFieldResponse":
        return cls(
            key=value.key, label=value.label, type=value.type, value=format_value(value.value)
        )


SearchHitResponse.model_rebuild()


class FacetValueResponse(BaseModel):
    id: UUID
    name: str
    count: int = Field(description="Number of hits with this value")

    @classmethod
    def from_value(cls, value: FacetValue) -> "FacetValueResponse":
        return cls(id=value.id, name=value.name, count=value.count)


class FacetsResponse(BaseModel):
    """Hits of the whole filtered result list per value, most hits first (REQ-SRCH-9)."""

    repositories: list[FacetValueResponse]
    uploaders: list[FacetValueResponse]
    fields: list["FieldFacetResponse"] = Field(
        description="One per requested field facet, in request order (REQ-SRCH-11)"
    )


class FieldFacetValueResponse(BaseModel):
    value: str
    count: int = Field(description="Number of hits with this value")


class FieldFacetResponse(BaseModel):
    template_id: UUID
    key: str
    type: FieldType
    values: list[FieldFacetValueResponse] = Field(
        description="Most hits first, then by value; at most 20"
    )
    missing: int = Field(description="Number of hits without a value")

    @classmethod
    def from_facet(cls, facet: FieldFacet) -> "FieldFacetResponse":
        return cls(
            template_id=facet.field.template_id,
            key=facet.field.key,
            type=facet.field.type,
            values=[FieldFacetValueResponse(value=v.value, count=v.count) for v in facet.values],
            missing=facet.missing,
        )


FacetsResponse.model_rebuild()


class SearchResponse(BaseModel):
    items: list[SearchHitResponse] = Field(description="One hit per document (REQ-SRCH-3)")
    total: int = Field(description="Number of hits in all pages")
    offset: int
    limit: int
    semantic: bool = Field(
        description=(
            "false if semantic matching was asked for but the query could not be embedded: the "
            "hits then come from keyword and exact-term matching only and can miss paraphrases "
            "(ADR-0009); also false for a search by filter only"
        )
    )
    facets: FacetsResponse

    @classmethod
    def from_result(cls, result: SearchResult) -> "SearchResponse":
        return cls(
            items=[SearchHitResponse.from_hit(hit) for hit in result.hits],
            total=result.total,
            offset=result.offset,
            limit=result.limit,
            semantic=result.semantic,
            facets=FacetsResponse(
                repositories=[FacetValueResponse.from_value(v) for v in result.facets.repositories],
                uploaders=[FacetValueResponse.from_value(v) for v in result.facets.uploaders],
                fields=[FieldFacetResponse.from_facet(f) for f in result.facets.fields],
            ),
        )


class TurnRequest(BaseModel):
    """An earlier question and the answer the client showed for it."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=QUESTION_MAX_LENGTH)
    answer: str = Field(
        max_length=HISTORY_ANSWER_MAX_LENGTH,
        description="The answer text; empty if no answer was available",
    )

    def to_turn(self) -> Turn:
        return Turn(question=self.question, answer=self.answer)


_HISTORY: Any = Field(
    default_factory=list,
    max_length=HISTORY_MAX_TURNS,
    description=(
        "The last questions and answers of the conversation, oldest first, if the question is "
        "a follow-up (REQ-ANS-6). The question is then first rewritten into a standalone "
        "question by the answer provider, which also gets these turns; that question is "
        "searched and answered and returned as `search_question`."
    ),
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
    filters: SearchFilters | None = Field(
        default=None,
        description=(
            "Narrow the passages like a search (US-17); a minimum similarity can only make the "
            "relevance rule stricter"
        ),
    )
    history: list[TurnRequest] = _HISTORY

    def turns(self) -> list[Turn]:
        return [turn.to_turn() for turn in self.history]


class AnswerSourceResponse(BaseModel):
    number: int = Field(description="The passage's number n, cited in the answer as [n]")
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int = Field(description="Page of the passage (1-based)")
    cited: bool = Field(description="Whether the answer cites this passage")
    passage_id: UUID | None = None
    boxes: list[tuple[float, float, float, float]] = Field(
        default_factory=list,
        description="Passage rectangles as page fractions from top left (left, top, right, bottom)",
    )
    quote: str | None = Field(default=None, description="Verbatim evidence located in this passage")
    supported: bool | None = Field(
        default=None, description="Local citation review, null if unconfirmed"
    )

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
            passage_id=source.passage_id,
            boxes=list(source.boxes),
            quote=source.quote,
            supported=source.supported,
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
    search_question: str | None = Field(
        default=None,
        description=(
            "The standalone question a follow-up question was rewritten to and answered as; "
            "null without `history`"
        ),
    )

    @classmethod
    def from_result(cls, result: AnswerResult) -> "AnswerResponse":
        return cls(
            answered=result.answered,
            answer=result.answer,
            message=None if result.answered else NO_ANSWER_MESSAGE,
            sources=[AnswerSourceResponse.from_source(source) for source in result.sources],
            semantic=result.semantic,
            search_question=result.search_question,
        )


_CONTEXT_NAME = Field(
    min_length=1,
    max_length=CONTEXT_NAME_MAX_LENGTH,
    description="1 to 100 characters; surrounding whitespace is removed",
    examples=["Rahmenverträge 2024"],
)


class ContextCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = _CONTEXT_NAME
    document_ids: list[UUID] = Field(
        default_factory=list,
        max_length=CONTEXT_MAX_DOCUMENTS,
        description="Documents to select; 404 if the caller cannot read one of them",
    )


class ContextUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = _CONTEXT_NAME


class ContextDocumentResponse(BaseModel):
    id: UUID
    name: str
    repository_id: UUID
    repository_name: str
    uploader: UploaderResponse
    uploaded_at: datetime
    status: ProcessingStatus = Field(
        description="Only `indexed` documents contribute passages to answers"
    )
    added_at: datetime

    @classmethod
    def from_view(cls, view: SelectedDocumentView) -> "ContextDocumentResponse":
        document = view.document
        return cls(
            id=document.id,
            name=document.name,
            repository_id=document.repository_id,
            repository_name=view.repository_name,
            uploader=UploaderResponse(id=document.uploader_id, username=view.uploader_username),
            uploaded_at=document.uploaded_at,
            status=document.processing_status,
            added_at=view.added_at,
        )


class ContextPassageResponse(BaseModel):
    id: UUID = Field(description="The passage (chunk) ID")
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int = Field(description="Page of the passage (1-based)")
    text: str = Field(description="The whole passage, headings included")
    added_at: datetime

    @classmethod
    def from_view(cls, view: SelectedPassageView) -> "ContextPassageResponse":
        return cls(
            id=view.chunk_id,
            document_id=view.document.id,
            document_name=view.document.name,
            repository_id=view.document.repository_id,
            repository_name=view.repository_name,
            page=view.page,
            text=view.text,
            added_at=view.added_at,
        )


class ContextResponse(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    documents: list[ContextDocumentResponse] = Field(
        description="Selected documents the caller may read now, in the order they were added"
    )
    passages: list[ContextPassageResponse] = Field(
        description=(
            "Single passages selected without their whole document, of documents the caller "
            "may read now, in the order they were added (REQ-CTX-5)"
        )
    )
    unavailable_count: int = Field(
        description=(
            "Selected documents and passages the caller may not read now (role revoked, "
            "document or repository deactivated); they are neither listed nor used (REQ-CTX-3)"
        )
    )

    @classmethod
    def from_view(cls, view: ContextView) -> "ContextResponse":
        context = view.context
        return cls(
            id=context.id,
            name=context.name,
            created_at=context.created_at,
            updated_at=context.updated_at,
            documents=[ContextDocumentResponse.from_view(d) for d in view.documents],
            passages=[ContextPassageResponse.from_view(p) for p in view.passages],
            unavailable_count=view.unavailable,
        )


class ContextSummaryResponse(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    document_count: int = Field(description="Selected documents, including unavailable ones")
    passage_count: int = Field(description="Selected passages, including unavailable ones")

    @classmethod
    def from_summary(cls, summary: ContextSummary) -> "ContextSummaryResponse":
        context = summary.context
        return cls(
            id=context.id,
            name=context.name,
            created_at=context.created_at,
            updated_at=context.updated_at,
            document_count=summary.document_count,
            passage_count=summary.passage_count,
        )


class ContextListResponse(BaseModel):
    items: list[ContextSummaryResponse]
    total: int = Field(description="Number of the caller's contexts in all pages")
    offset: int
    limit: int

    @classmethod
    def from_page(cls, page: ContextPage) -> "ContextListResponse":
        return cls(
            items=[ContextSummaryResponse.from_summary(s) for s in page.items],
            total=page.total,
            offset=page.offset,
            limit=page.limit,
        )


class ContextQuestion(BaseModel):
    """A question about the documents of a context."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1,
        max_length=QUESTION_MAX_LENGTH,
        description="The question in natural language (REQ-CTX-4)",
        examples=["Welche Kündigungsfristen gelten?"],
    )
    history: list[TurnRequest] = _HISTORY

    def turns(self) -> list[Turn]:
        return [turn.to_turn() for turn in self.history]


class MapRequest(BaseModel):
    """The passage map of all repositories the Principal may search, or of the listed ones."""

    model_config = ConfigDict(extra="forbid")

    repository_ids: list[UUID] | None = Field(
        default=None,
        max_length=1000,
        description=(
            "Restrict the map to these repositories; 404 if the Principal has no role in one of "
            "them. Left out: all repositories the Principal may search."
        ),
    )
    question: str | None = Field(
        default=None,
        min_length=1,
        max_length=QUESTION_MAX_LENGTH,
        description="Place this question in the map, with its most similar passages (REQ-MAP-3)",
        examples=["Wann muss die Rechnung bezahlt werden?"],
    )


class MapPassageResponse(BaseModel):
    chunk_id: UUID
    document_id: UUID
    document_name: str
    repository_id: UUID
    repository_name: str
    page: int
    language: TextSearchConfig = Field(description="Detected language; simple if unknown")
    excerpt: str = Field(description="The start of the passage")
    x: float
    y: float


class MapNeighbourResponse(BaseModel):
    index: int = Field(description="Position of the passage in `items`")
    similarity: float = Field(description="Cosine similarity of the full embeddings")


class MapQuestionResponse(BaseModel):
    text: str
    x: float
    y: float
    nearest: list[MapNeighbourResponse] = Field(description="Most similar passages first")


class MapThresholdsResponse(BaseModel):
    search: float = Field(description="Minimum similarity of a semantic search match")
    answer: float = Field(description="Minimum similarity of a passage used for an answer")


class MapResponse(BaseModel):
    items: list[MapPassageResponse] = Field(
        description="The passages, newest documents first (REQ-MAP-1, REQ-MAP-2)"
    )
    total: int = Field(description="Embedded passages in scope; more than `items` if capped")
    question: MapQuestionResponse | None = Field(
        description="The question placed in the map; null without a question or if `semantic` "
        "is false"
    )
    semantic: bool = Field(description="false if the question could not be embedded")
    thresholds: MapThresholdsResponse

    @classmethod
    def from_map(cls, result: PassageMap) -> "MapResponse":
        question = None
        if result.question is not None:
            placement = result.question.placement
            question = MapQuestionResponse(
                text=result.question.text,
                x=placement.point.x,
                y=placement.point.y,
                nearest=[
                    MapNeighbourResponse(index=n.index, similarity=round(n.similarity, 4))
                    for n in placement.nearest
                ],
            )
        return cls(
            items=[
                MapPassageResponse(
                    chunk_id=p.chunk_id,
                    document_id=p.document_id,
                    document_name=p.document_name,
                    repository_id=p.repository_id,
                    repository_name=p.repository_name,
                    page=p.page,
                    language=p.language,
                    excerpt=map_excerpt(p.text),
                    x=point.x,
                    y=point.y,
                )
                for p, point in zip(result.passages, result.points, strict=True)
            ],
            total=result.total,
            question=question,
            semantic=result.semantic,
            thresholds=MapThresholdsResponse(
                search=result.thresholds.search, answer=result.thresholds.answer
            ),
        )
