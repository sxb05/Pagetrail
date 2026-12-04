from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path
from urllib.parse import urlsplit

from alembic import context
from sqlalchemy import BigInteger, Column, DateTime, Identity, MetaData, Table, create_engine, pool, text
from sqlalchemy.engine import URL, make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"
sys.path.insert(0, str(BACKEND_ROOT))
os.chdir(BACKEND_ROOT)

from app.db.base import Base
from app.db import models as _models  # noqa: F401
from app.services.rag import rag_documents

target_metadata = MetaData()
for table in Base.metadata.tables.values():
    table.to_metadata(target_metadata)
rag_documents.to_metadata(target_metadata)

# The application baseline explicitly owns this legacy table; keeping it in
# metadata prevents autogenerate from proposing its removal.
Table(
    "keep_alive_logs",
    target_metadata,
    Column("id", BigInteger, Identity(), primary_key=True, nullable=False),
    Column("pinged_at", DateTime(timezone=True), nullable=True, server_default=text("now()")),
)

LANGGRAPH_MANAGED_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


def include_object(obj, name, type_, reflected, compare_to):
    return not (
        type_ == "table"
        and reflected
        and name in LANGGRAPH_MANAGED_TABLES
    )

config = context.config
if config.config_file_name is not None:
    fileConfig(str(ALEMBIC_INI))


def _migration_url() -> URL:
    url = os.getenv("ALEMBIC_DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "ALEMBIC_DATABASE_URL is required. Refuse to guess a migration target."
        )
    if url.startswith(("f\"", "f'", "F\"", "F'")):
        raise RuntimeError("ALEMBIC_DATABASE_URL must be a literal PostgreSQL URL.")
    parsed = make_url(url)
    if parsed.get_backend_name() not in {"postgresql", "postgres"}:
        raise RuntimeError("ALEMBIC_DATABASE_URL must use PostgreSQL.")
    if parsed.host is None:
        raise RuntimeError("ALEMBIC_DATABASE_URL must include a database host.")
    return parsed.set(drivername="postgresql+psycopg")


def _target_description(url: URL) -> str:
    parsed = make_url(url)
    return f"{parsed.host}:{parsed.port or 5432}/{parsed.database}"


migration_url = _migration_url()


def run_migrations_offline() -> None:
    context.configure(
        url=migration_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    host_info = _target_description(migration_url)
    print(f"Applying migrations to: {host_info}")
    connectable = create_engine(
        migration_url,
        poolclass=pool.NullPool,
        connect_args={"sslmode": "require", "connect_timeout": 5},
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
