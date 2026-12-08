"""Use cases of US-20: extraction templates, global and per repository (REQ-EXT-1..4,
ADR-0019).

Global templates are managed by Global Admins and readable by every user; repository templates
by the repository's Repo Admins (or a Global Admin) and readable by its members. A repository
enables global templates and may set one of its available templates as its default.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from intellidoc_platform.application.ports import Clock, UnitOfWork, UnitOfWorkFactory
from intellidoc_platform.application.repositories import require_role
from intellidoc_platform.domain.access import (
    effective_role,
    ensure_can_manage_global_templates,
    template_not_found,
)
from intellidoc_platform.domain.errors import InvalidValue, NotFound
from intellidoc_platform.domain.extraction import (
    Template,
    TemplateField,
    template_description,
    template_fields,
    template_name,
)
from intellidoc_platform.domain.repositories import Role
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AvailableTemplate:
    """A template available in a repository; ``is_default`` if it is the repository's default."""

    template: Template
    is_default: bool


@dataclass(frozen=True)
class RepositoryTemplates:
    """What a repository member sees of the repository's templates (REQ-EXT-3)."""

    available: list[AvailableTemplate]
    default_template_id: UUID | None
    enabled_global_ids: set[UUID]


def visible_template(uow: UnitOfWork, principal: Principal, template_id: UUID) -> Template:
    """The template if the Principal may read it: global, or of an active repository in which
    they have a role (REQ-EXT-4); otherwise ``NotFound``."""
    template = uow.templates.get(template_id)
    if template is None:
        raise template_not_found()
    if template.repository_id is not None:
        repository = uow.repositories.get(template.repository_id)
        membership = uow.memberships.get_role(template.repository_id, principal.user_id)
        if effective_role(principal, repository, membership) is None:
            raise template_not_found()
    return template


def require_available(uow: UnitOfWork, repository_id: UUID, template_id: UUID) -> Template:
    """The template if it is available in the repository, else ``InvalidValue`` (422)."""
    for template in uow.templates.list_available(repository_id):
        if template.id == template_id:
            return template
    raise InvalidValue("The template is not available in this repository.")


class TemplateManagement:
    def __init__(self, unit_of_work: UnitOfWorkFactory, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    def create(
        self,
        principal: Principal,
        *,
        repository_id: UUID | None,
        name: str,
        description: str | None,
        fields: Sequence[TemplateField],
    ) -> Template:
        """A global template (Global Admin) or a template of a repository (its Repo Admin)."""
        now = self._clock.now()
        template = Template(
            id=uuid4(),
            repository_id=repository_id,
            name=template_name(name),
            description=template_description(description),
            fields=template_fields(fields),
            created_at=now,
            updated_at=now,
        )
        with self._unit_of_work() as uow:
            if repository_id is None:
                ensure_can_manage_global_templates(principal)
            else:
                require_role(uow, principal, repository_id, Role.REPO_ADMIN)
            uow.templates.add(template)
            uow.commit()
        logger.info("Template %s created by %s", template.id, principal.user_id)
        return template

    def get(self, principal: Principal, template_id: UUID) -> Template:
        with self._unit_of_work() as uow:
            return visible_template(uow, principal, template_id)

    def list_global(self) -> list[Template]:
        """The active global templates, for every user (REQ-EXT-3)."""
        with self._unit_of_work() as uow:
            return uow.templates.list_global()

    def update(
        self,
        principal: Principal,
        template_id: UUID,
        *,
        name: str,
        description: str | None,
        fields: Sequence[TemplateField],
    ) -> Template:
        """Change an active template (REQ-EXT-2); removed fields lose their values, and the
        ``fields`` chunks of the template's documents are rebuilt with their next extraction."""
        with self._unit_of_work() as uow:
            template = self._changeable(uow, principal, template_id)
            removed = template.change(
                name=name, description=description, fields=fields, now=self._clock.now()
            )
            uow.templates.update(template)
            if removed:
                uow.extractions.delete_values_of_fields(template.id, removed)
                uow.chunks.delete_fields_of_template(template.id)
            uow.commit()
        logger.info(
            "Template %s changed to version %d by %s",
            template_id,
            template.version,
            principal.user_id,
        )
        return template

    def deactivate(self, principal: Principal, template_id: UUID) -> None:
        """The template can no longer be chosen and is no longer a default; values stay."""
        with self._unit_of_work() as uow:
            template = self._changeable(uow, principal, template_id)
            template.active = False
            template.updated_at = self._clock.now()
            uow.templates.update(template)
            uow.templates.clear_default(template.id)
            uow.commit()
        logger.info("Template %s deactivated by %s", template_id, principal.user_id)

    def repository_templates(
        self, principal: Principal, repository_id: UUID
    ) -> RepositoryTemplates:
        """The templates available in a repository, for every member (REQ-EXT-3)."""
        with self._unit_of_work() as uow:
            repository, _ = require_role(uow, principal, repository_id, Role.READER)
            available = uow.templates.list_available(repository_id)
            enabled = uow.templates.enabled_ids(repository_id)
        default = repository.default_template_id
        return RepositoryTemplates(
            available=[AvailableTemplate(t, t.id == default) for t in available],
            default_template_id=default,
            enabled_global_ids=enabled,
        )

    def set_enabled(
        self, principal: Principal, repository_id: UUID, template_id: UUID, *, enabled: bool
    ) -> None:
        """Enable or disable a global template for a repository (REQ-EXT-3)."""
        with self._unit_of_work() as uow:
            require_role(uow, principal, repository_id, Role.REPO_ADMIN, for_update=True)
            template = uow.templates.get(template_id)
            if template is None:
                raise template_not_found()
            if not template.is_global:
                raise InvalidValue("Only global templates are enabled for a repository.")
            if enabled:
                if not template.active:
                    raise template_not_found()
                uow.templates.enable(repository_id, template_id)
            else:
                uow.templates.disable(repository_id, template_id)
                uow.templates.clear_default(template_id, repository_id=repository_id)
            uow.commit()

    def set_default(
        self, principal: Principal, repository_id: UUID, template_id: UUID | None
    ) -> None:
        """Set or clear the repository's default template (REQ-EXT-3)."""
        with self._unit_of_work() as uow:
            repository, _ = require_role(
                uow, principal, repository_id, Role.REPO_ADMIN, for_update=True
            )
            if template_id is not None:
                require_available(uow, repository_id, template_id)
            repository.default_template_id = template_id
            uow.repositories.update(repository)
            uow.commit()

    @staticmethod
    def _changeable(uow: UnitOfWork, principal: Principal, template_id: UUID) -> Template:
        template = uow.templates.get(template_id, for_update=True)
        if template is None or not template.active:
            raise template_not_found()
        if template.repository_id is None:
            ensure_can_manage_global_templates(principal)
        else:
            try:
                require_role(uow, principal, template.repository_id, Role.REPO_ADMIN)
            except NotFound:
                raise template_not_found() from None
        return template
