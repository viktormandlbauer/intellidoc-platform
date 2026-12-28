"""Composition root of the one-shot migration job (architecture.md §3).

Applies the database migrations, creates the object store bucket if it is missing, then
bootstraps the first Global Admin (REQ-USR-1).
Run with ``python -m intellidoc_platform.bootstrap.migrate``; exits non-zero on failure.
"""

import logging
import sys

from intellidoc_platform.adapters.outbound.auth.argon2_hasher import Argon2PasswordHasher
from intellidoc_platform.adapters.outbound.postgres import migrations_runner
from intellidoc_platform.adapters.outbound.postgres.unit_of_work import (
    PostgresUnitOfWork,
    create_database_engine,
)
from intellidoc_platform.application.bootstrap import BootstrapCredentials, BootstrapGlobalAdmin
from intellidoc_platform.bootstrap.config import MigrationSettings, object_store
from intellidoc_platform.bootstrap.logs import configure_logging
from intellidoc_platform.domain.errors import DomainError

logger = logging.getLogger(__name__)


def _credentials(settings: MigrationSettings) -> BootstrapCredentials | None:
    if settings.bootstrap_admin_username and settings.bootstrap_admin_password:
        return BootstrapCredentials(
            username=settings.bootstrap_admin_username,
            password=settings.bootstrap_admin_password.get_secret_value(),
        )
    return None


def run(settings: MigrationSettings) -> None:
    database_url = settings.database_url.get_secret_value()
    logger.info("Applying database migrations")
    migrations_runner.upgrade(database_url)
    logger.info("Ensuring the object store bucket exists")
    object_store(settings).ensure_bucket()
    engine = create_database_engine(database_url)
    try:
        bootstrap = BootstrapGlobalAdmin(lambda: PostgresUnitOfWork(engine), Argon2PasswordHasher())
        bootstrap.run(_credentials(settings))
    finally:
        engine.dispose()


def main() -> int:
    settings = MigrationSettings()
    configure_logging(settings.log_level)
    try:
        run(settings)
    except DomainError as error:
        logger.error("Migration job failed: %s", error.message)
        return 1
    logger.info("Migration job finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())
