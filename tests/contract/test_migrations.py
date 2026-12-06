"""The migrations apply, roll back and re-apply cleanly on PostgreSQL."""

import pytest
from sqlalchemy import Engine, inspect

from intellidoc_platform.adapters.outbound.postgres import migrations_runner

pytestmark = pytest.mark.postgres


def test_migrations_downgrade_and_upgrade(postgres_url: str, postgres_engine: Engine) -> None:
    migrations_runner.downgrade(postgres_url, "base")
    assert "users" not in inspect(postgres_engine).get_table_names()

    migrations_runner.upgrade(postgres_url)
    columns = {c["name"] for c in inspect(postgres_engine).get_columns("users")}
    assert columns == {
        "id",
        "username",
        "password_hash",
        "active",
        "is_global_admin",
        "token_version",
    }
