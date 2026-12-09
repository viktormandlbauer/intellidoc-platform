"""``SystemSettings`` in PostgreSQL (diagrams/erd.md, ADR-0010)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert

from intellidoc_platform.adapters.outbound.postgres.tables import system_settings
from intellidoc_platform.application.ports import StoredSetting


class PostgresSystemSettings:
    """Reads and writes each setting in its own short transaction, without a cache."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, name: str) -> str | None:
        with self._engine.connect() as connection:
            value = connection.execute(
                select(system_settings.c.value).where(system_settings.c.name == name)
            ).scalar_one_or_none()
        return value

    def read(self, name: str) -> StoredSetting | None:
        with self._engine.connect() as connection:
            row = connection.execute(
                select(
                    system_settings.c.value,
                    system_settings.c.updated_by,
                    system_settings.c.updated_at,
                ).where(system_settings.c.name == name)
            ).one_or_none()
        if row is None:
            return None
        return StoredSetting(value=row.value, updated_by=row.updated_by, updated_at=row.updated_at)

    def put(self, name: str, value: str, *, updated_by: UUID, updated_at: datetime) -> None:
        statement = insert(system_settings).values(
            name=name, value=value, updated_by=updated_by, updated_at=updated_at
        )
        statement = statement.on_conflict_do_update(
            index_elements=[system_settings.c.name],
            set_={"value": value, "updated_by": updated_by, "updated_at": updated_at},
        )
        with self._engine.begin() as connection:
            connection.execute(statement)
