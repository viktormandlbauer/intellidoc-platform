"""The migrations apply, roll back and re-apply cleanly on PostgreSQL."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from intellidoc_platform.adapters.outbound.postgres import migrations_runner
from intellidoc_platform.adapters.outbound.postgres.tables import metadata

pytestmark = pytest.mark.postgres


def test_migrations_downgrade_and_upgrade(postgres_url: str, postgres_engine: Engine) -> None:
    migrations_runner.downgrade(postgres_url, "base")
    assert set(inspect(postgres_engine).get_table_names()) <= {"alembic_version"}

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
    assert set(inspect(postgres_engine).get_table_names()) == {
        "alembic_version",
        "users",
        "repositories",
        "repository_memberships",
        "documents",
        "outbox_jobs",
        "chunks",
        "system_settings",
        "contexts",
        "context_documents",
        "context_passages",
        "extraction_templates",
        "repository_templates",
        "document_extractions",
        "field_values",
    }
    chunk_columns = {c["name"]: c for c in inspect(postgres_engine).get_columns("chunks")}
    # BAAI/bge-m3 vectors (ADR-0014); empty for chunks indexed before the model existed.
    assert str(chunk_columns["embedding"]["type"]) == "VECTOR(1024)"
    assert chunk_columns["embedding"]["nullable"]
    assert "embedding_model" in chunk_columns
    indexes = {i["name"] for i in inspect(postgres_engine).get_indexes("chunks")}
    assert "ix_chunks_embedding" in indexes
    # Answers and extraction use the local model until a Global Admin changes them (ADR-0010,
    # ADR-0021).
    with postgres_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT name, value, updated_by FROM system_settings ORDER BY name")
        ).all()
    assert [tuple(row) for row in rows] == [
        ("answer_provider", "local", None),
        ("extraction_provider", "local", None),
    ]


def test_migrations_match_the_table_definitions(postgres_engine: Engine) -> None:
    """tables.py, used by the queries, describes the schema the migrations create."""
    with postgres_engine.connect() as connection:
        context = MigrationContext.configure(connection)
        differences = compare_metadata(context, metadata)

    assert differences == []
