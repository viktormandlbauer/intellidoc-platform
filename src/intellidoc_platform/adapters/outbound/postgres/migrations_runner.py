"""Apply the Alembic migrations programmatically (used by the migration job and the tests)."""

from alembic import command
from alembic.config import Config

SCRIPT_LOCATION = "intellidoc_platform.adapters.outbound.postgres:migrations"


def _config(database_url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    # ConfigParser interpolation would treat "%" in a URL-encoded password as a reference.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def upgrade(database_url: str, revision: str = "head") -> None:
    command.upgrade(_config(database_url), revision)


def downgrade(database_url: str, revision: str) -> None:
    command.downgrade(_config(database_url), revision)
