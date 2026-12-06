"""Table definitions used by the repositories and as the Alembic target metadata.

The schema itself is created only by the migrations in ``migrations/versions``.
"""

from sqlalchemy import Boolean, Column, Index, Integer, MetaData, Table, Text, func
from sqlalchemy.dialects.postgresql import UUID

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

USERNAME_UNIQUE_INDEX = "uq_users_username_lower"

users = Table(
    "users",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("username", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("is_global_admin", Boolean, nullable=False),
    Column("token_version", Integer, nullable=False),
)
# Usernames are unique case-insensitively (diagrams/erd.md).
Index(USERNAME_UNIQUE_INDEX, func.lower(users.c.username), unique=True)
