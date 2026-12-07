"""``SystemSettings`` in PostgreSQL (diagrams/erd.md, ADR-0010)."""

from sqlalchemy import Engine, select

from intellidoc_platform.adapters.outbound.postgres.tables import system_settings


class PostgresSystemSettings:
    """Reads each setting in its own short transaction, without a cache."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, name: str) -> str | None:
        with self._engine.connect() as connection:
            value = connection.execute(
                select(system_settings.c.value).where(system_settings.c.name == name)
            ).scalar_one_or_none()
        return value
