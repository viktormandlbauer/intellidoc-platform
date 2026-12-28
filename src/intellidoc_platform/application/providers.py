"""Use cases of US-16 and US-25: a Global Admin chooses which language model serves answers and
which serves extraction (REQ-ANS-5, REQ-EXT-10, ADR-0010, ADR-0021).

The operator configures each provider's connection (base URL, model, API key) in the deployment;
the Global Admin decides with one system-wide setting per purpose which of them is used.
Enabling the external provider needs both, so no single configuration mistake sends text out.
Switching back to ``local`` is always possible, also when the local model is left out, so the
decision can be revoked at once.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from intellidoc_platform.application.ports import Clock, SystemSettings
from intellidoc_platform.domain.access import ensure_can_manage_model_providers
from intellidoc_platform.domain.errors import Conflict, ServiceUnavailable
from intellidoc_platform.domain.providers import ModelProvider
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)


class ExternalProviderNotConfigured(Conflict):
    """The operator has configured no connection to an external provider for this purpose."""

    code = "external_provider_not_configured"

    def __init__(self, purpose: str) -> None:
        super().__init__(
            f"The external provider cannot be enabled for {purpose}: the operator has not "
            "configured a connection to it."
        )


class ProviderSettingUnavailable(ServiceUnavailable):
    """The setting cannot be read or written."""

    code = "provider_setting_unavailable"

    def __init__(self) -> None:
        super().__init__("The provider setting cannot be read or changed right now.")


@dataclass(frozen=True)
class ProviderConnection:
    """What a Global Admin sees of a configured connection: never its URL path or API key."""

    model: str
    host: str
    """Host name of the base URL, e.g. ``api.deepinfra.com``, so the Global Admin can check
    whose data processing terms apply."""


@dataclass(frozen=True)
class ProviderState:
    provider: ModelProvider
    updated_by: UUID | None
    """The Global Admin who changed it last; ``None`` while it is the installation default."""
    updated_at: datetime
    connections: Mapping[ModelProvider, ProviderConnection]
    """The providers with a configured connection."""


class ProviderSettings:
    """One provider setting, e.g. ``answer_provider`` for answers."""

    def __init__(
        self,
        settings: SystemSettings,
        clock: Clock,
        connections: Mapping[ModelProvider, ProviderConnection],
        *,
        setting: str,
        purpose: str,
    ) -> None:
        """``connections`` holds the providers whose connection the operator configured for
        this purpose; ``purpose`` names it in messages and logs, e.g. ``answers``."""
        self._settings = settings
        self._clock = clock
        self._connections = dict(connections)
        self._setting = setting
        self._purpose = purpose

    def read(self, principal: Principal) -> ProviderState:
        ensure_can_manage_model_providers(principal)
        return self._state()

    def change(self, principal: Principal, provider: ModelProvider) -> ProviderState:
        """Takes effect with the next request or job of this purpose. Enabling the external
        provider without a configured connection raises ``ExternalProviderNotConfigured``."""
        ensure_can_manage_model_providers(principal)
        if provider is ModelProvider.EXTERNAL and provider not in self._connections:
            logger.warning(
                "Security: Global Admin %s tried to enable the external provider for %s, "
                "which has no configured connection",
                principal.user_id,
                self._purpose,
            )
            raise ExternalProviderNotConfigured(self._purpose)
        previous = self._state().provider
        try:
            self._settings.put(
                self._setting,
                provider.value,
                updated_by=principal.user_id,
                updated_at=self._clock.now(),
            )
        except Exception as error:
            # Only the error type: messages can contain connection details.
            logger.warning("Writing the %s setting failed: %s", self._setting, type(error).__name__)
            raise ProviderSettingUnavailable() from None
        logger.warning(
            "Security: provider for %s changed from %s to %s by Global Admin %s",
            self._purpose,
            previous,
            provider,
            principal.user_id,
        )
        return self._state()

    def current(self) -> ModelProvider | None:
        """The active provider for the health endpoint; ``None`` if it cannot be determined."""
        try:
            return ModelProvider(self._settings.get(self._setting) or "")
        except Exception:  # health reports "unknown" for any failure
            return None

    def _state(self) -> ProviderState:
        try:
            stored = self._settings.read(self._setting)
            provider = ModelProvider(stored.value) if stored is not None else None
        except Exception as error:
            logger.warning("Reading the %s setting failed: %s", self._setting, type(error).__name__)
            raise ProviderSettingUnavailable() from None
        if stored is None or provider is None:
            logger.warning("The %s setting does not exist", self._setting)
            raise ProviderSettingUnavailable()
        return ProviderState(
            provider=provider,
            updated_by=stored.updated_by,
            updated_at=stored.updated_at,
            connections=self._connections,
        )


def select_provider(settings: SystemSettings, setting: str) -> ModelProvider | None:
    """The provider the setting names, read now without a cache; ``None`` if it cannot be read
    or has an unknown value, so the caller fails closed (ADR-0010, ADR-0021)."""
    try:
        value = settings.get(setting)
    except Exception as error:
        # Only the error type: messages can contain connection details.
        logger.warning("Reading the %s setting failed: %s", setting, type(error).__name__)
        return None
    try:
        return ModelProvider(value or "")
    except ValueError:
        logger.warning("The %s setting has an unknown value", setting)
        return None
