"""Alembic environment: runs the migrations online against one connection.

The database URL comes from ``sqlalchemy.url`` in the Alembic configuration, which
``migrations_runner.upgrade`` sets, or else from ``INTELLIDOC_DATABASE_URL`` (Alembic CLI).
"""

import os

from alembic import context
from sqlalchemy import create_engine

from intellidoc_platform.adapters.outbound.postgres.tables import metadata

config = context.config
url = config.get_main_option("sqlalchemy.url") or os.environ.get("INTELLIDOC_DATABASE_URL")
if not url:
    raise RuntimeError("Set INTELLIDOC_DATABASE_URL to run migrations.")

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
