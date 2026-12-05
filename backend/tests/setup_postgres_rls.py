"""Provision RLS fixtures in a dedicated local PostgreSQL test database."""

import os
from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url


DATABASE_NAME = "pagetrail_rls_test"
TEST_ROLE = "pagetrail_test_runtime"
PROTECTED_TABLES = (
    "users",
    "conversations",
    "rag_documents",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
    "alembic_version",
)


def _local_conninfo(variable: str) -> tuple[str, str, str]:
    value = os.getenv(variable)
    if not value:
        raise RuntimeError(f"{variable} must be set to a local test database URL.")
    url = make_url(value)
    if url.get_backend_name() != "postgresql":
        raise RuntimeError(f"{variable} must use PostgreSQL.")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(f"{variable} must use a loopback host.")
    if url.database != DATABASE_NAME:
        raise RuntimeError(f"{variable} must target {DATABASE_NAME}.")
    conninfo = make_conninfo(
        host=url.host,
        port=url.port or 5432,
        dbname=url.database,
        user=url.username,
        password=url.password,
        sslmode=url.query.get("sslmode", "prefer"),
        connect_timeout=5,
    )
    return conninfo, url.username or "", url.database


def _table_names(connection: psycopg.Connection) -> set[str]:
    return set(
        row["tablename"]
        for row in connection.execute(
            """
            SELECT tablename
            FROM pg_catalog.pg_tables
            WHERE schemaname = 'public'
            """
        ).fetchall()
    )


def main() -> None:
    test_conninfo, test_user, test_database = _local_conninfo(
        "PAGETRAIL_TEST_POSTGRES_URL"
    )
    admin_conninfo, admin_user, admin_database = _local_conninfo(
        "PAGETRAIL_TEST_POSTGRES_ADMIN_URL"
    )
    if test_database != admin_database or test_user != TEST_ROLE:
        raise RuntimeError(
            f"The test URL must log in as {TEST_ROLE}; both URLs must target "
            f"{DATABASE_NAME}."
        )
    if not admin_user or admin_user == test_user:
        raise RuntimeError("The fixture owner URL must use a separate database role.")

    with psycopg.connect(test_conninfo) as test_connection:
        role = test_connection.execute(
            """
            SELECT rolsuper, rolbypassrls
            FROM pg_catalog.pg_roles
            WHERE rolname = current_user
            """
        ).fetchone()
        if role is None or role[0] or role[1]:
            raise RuntimeError(
                f"{TEST_ROLE} must be a non-superuser role with NOBYPASSRLS."
            )

    fixture_path = Path(__file__).with_name("postgres_rls_fixture.sql")
    fixture_sql = fixture_path.read_text(encoding="utf-8")
    with psycopg.connect(
        admin_conninfo,
        autocommit=True,
        row_factory=dict_row,
    ) as admin_connection:
        existing = _table_names(admin_connection).intersection(PROTECTED_TABLES)
        if existing:
            raise RuntimeError(
                "Refusing to modify a non-empty test database; protected "
                "tables already exist: " + ", ".join(sorted(existing))
            )
        PostgresSaver(admin_connection).setup()
        for statement in fixture_sql.split(";"):
            if statement.strip():
                admin_connection.execute(statement)

    print(
        "RLS test fixtures created in the dedicated local database. "
        "The runtime test role owns none of the protected tables."
    )


if __name__ == "__main__":
    main()
