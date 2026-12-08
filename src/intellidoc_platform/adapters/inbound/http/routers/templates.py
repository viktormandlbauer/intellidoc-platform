"""Extraction templates (US-20): global, per repository, and a repository's choice of them."""

from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from intellidoc_platform.adapters.inbound.http.dependencies import CurrentPrincipal, Services
from intellidoc_platform.adapters.inbound.http.errors import error_responses
from intellidoc_platform.adapters.inbound.http.schemas import (
    DefaultTemplateUpdate,
    RepositoryTemplatesResponse,
    TemplateBody,
    TemplateListResponse,
    TemplateResponse,
)

router = APIRouter(prefix="/templates", tags=["templates"])
repository_templates = APIRouter(prefix="/repositories/{repository_id}", tags=["templates"])


def _created(request: Request, response: Response, template_id: UUID) -> None:
    response.headers["Location"] = request.url_for("read_template", template_id=template_id).path


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a global template (Global Admin)",
    responses=error_responses(401, 403, 409, 422),
)
def create_global_template(
    body: TemplateBody,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
) -> TemplateResponse:
    """REQ-EXT-1, REQ-EXT-2. A global template can be enabled in every repository; 409 if an
    active global template has the name (case-insensitive)."""
    template = services.templates.create(
        principal,
        repository_id=None,
        name=body.name,
        description=body.description,
        fields=body.field_specs(),
    )
    _created(request, response, template.id)
    return TemplateResponse.from_template(template)


@router.get("", summary="List the global templates", responses=error_responses(401))
def list_global_templates(principal: CurrentPrincipal, services: Services) -> TemplateListResponse:
    """The active global templates, for every user (REQ-EXT-3)."""
    del principal  # authentication only
    return TemplateListResponse(
        items=[TemplateResponse.from_template(t) for t in services.templates.list_global()]
    )


@router.get(
    "/{template_id}",
    summary="Read a template",
    responses=error_responses(401, 404, 422),
)
def read_template(
    template_id: UUID, principal: CurrentPrincipal, services: Services
) -> TemplateResponse:
    """A global template, or one of a repository in which the caller has a role (REQ-EXT-4);
    also a deactivated one, so documents can show the template they were extracted with."""
    return TemplateResponse.from_template(services.templates.get(principal, template_id))


@router.put(
    "/{template_id}",
    summary="Change a template (Global Admin or Repo Admin)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def update_template(
    template_id: UUID, body: TemplateBody, principal: CurrentPrincipal, services: Services
) -> TemplateResponse:
    """REQ-EXT-2. Replaces name, description and fields and increases the version. Key and type
    of a field stay; choices can be added but not removed (422). Values of removed fields are
    deleted. Documents extracted with an older version are `outdated` until extracted again."""
    template = services.templates.update(
        principal,
        template_id,
        name=body.name,
        description=body.description,
        fields=body.field_specs(),
    )
    return TemplateResponse.from_template(template)


@router.post(
    "/{template_id}/deactivate",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate a template (Global Admin or Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def deactivate_template(template_id: UUID, principal: CurrentPrincipal, services: Services) -> None:
    """The template can no longer be chosen and is no repository's default any more; documents
    keep their values and stay searchable by them."""
    services.templates.deactivate(principal, template_id)


@repository_templates.get(
    "/templates",
    summary="List a repository's templates (Reader)",
    responses=error_responses(401, 404, 422),
)
def list_repository_templates(
    repository_id: UUID, principal: CurrentPrincipal, services: Services
) -> RepositoryTemplatesResponse:
    """The templates that can be chosen in the repository: its own active templates and the
    enabled active global ones, ordered by name, and the default (REQ-EXT-3)."""
    view = services.templates.repository_templates(principal, repository_id)
    return RepositoryTemplatesResponse.from_view(view)


@repository_templates.post(
    "/templates",
    status_code=status.HTTP_201_CREATED,
    summary="Create a repository template (Repo Admin)",
    responses=error_responses(401, 403, 404, 409, 422),
)
def create_repository_template(
    repository_id: UUID,
    body: TemplateBody,
    principal: CurrentPrincipal,
    services: Services,
    request: Request,
    response: Response,
) -> TemplateResponse:
    """REQ-EXT-1, REQ-EXT-2. Only members of the repository can read it; 409 if an active
    template of the repository has the name (case-insensitive)."""
    template = services.templates.create(
        principal,
        repository_id=repository_id,
        name=body.name,
        description=body.description,
        fields=body.field_specs(),
    )
    _created(request, response, template.id)
    return TemplateResponse.from_template(template)


@repository_templates.put(
    "/templates/{template_id}/enabled",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Enable a global template in a repository (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def enable_template(
    repository_id: UUID, template_id: UUID, principal: CurrentPrincipal, services: Services
) -> None:
    """REQ-EXT-3. Idempotent; 422 for a repository template, which is always available."""
    services.templates.set_enabled(principal, repository_id, template_id, enabled=True)


@repository_templates.delete(
    "/templates/{template_id}/enabled",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disable a global template in a repository (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def disable_template(
    repository_id: UUID, template_id: UUID, principal: CurrentPrincipal, services: Services
) -> None:
    """REQ-EXT-3. Idempotent; clears the default if it was this template. Documents keep it."""
    services.templates.set_enabled(principal, repository_id, template_id, enabled=False)


@repository_templates.put(
    "/default-template",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set a repository's default template (Repo Admin)",
    responses=error_responses(401, 403, 404, 422),
)
def set_default_template(
    repository_id: UUID,
    body: DefaultTemplateUpdate,
    principal: CurrentPrincipal,
    services: Services,
) -> None:
    """REQ-EXT-3, REQ-EXT-5. Uploads without an explicit choice get this template; 422 if it is
    not available in the repository."""
    services.templates.set_default(principal, repository_id, body.template_id)
