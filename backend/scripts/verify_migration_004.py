import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from scripts.verify_migration_target import PROJECT_OPERATION_TABLES  # noqa: E402


EXPECTED_PREVIOUS_REVISION = "003_personal_organizations"
TARGET_REVISION = "004_github_integration"
NEW_TABLES_004 = {"integration_repositories", "integration_install_states"}


def validate_database_target(url_value: str, expected_host: str) -> URL:
    clean_url = url_value.strip()
    if not clean_url:
        raise RuntimeError("ALEMBIC_DATABASE_URL is required")

    url = make_url(clean_url)
    if url.get_backend_name() not in {"postgresql", "postgres"} or not url.host:
        raise RuntimeError("ALEMBIC_DATABASE_URL must be a PostgreSQL URL")

    clean_host = expected_host.strip().lower()
    if not clean_host:
        raise RuntimeError("EXPECTED_DATABASE_HOST is required")

    if url.host.strip().lower() != clean_host:
        raise RuntimeError(
            f"Database host mismatch: expected {clean_host}, received {url.host}"
        )
    return url


def _get_alembic_revisions(connection, schema: str | None = "public") -> list[str]:
    inspector = inspect(connection)
    if not inspector.has_table("alembic_version", schema=schema):
        return []
    table_ref = f"{schema}.alembic_version" if schema else "alembic_version"
    return [
        row[0]
        for row in connection.execute(text(f"SELECT version_num FROM {table_ref}")).all()
    ]


def _verify_004_objects(connection, schema: str | None = "public") -> None:
    inspector = inspect(connection)
    existing = set(inspector.get_table_names(schema=schema))
    missing_tables = sorted(NEW_TABLES_004 - existing)
    if missing_tables:
        raise RuntimeError(
            "Migration 004 verification failed; missing tables: " + ", ".join(missing_tables)
        )
    conn_cols = {
        col["name"]
        for col in inspector.get_columns("integration_connections", schema=schema)
    }
    if "external_account_type" not in conn_cols:
        raise RuntimeError(
            "Migration 004 verification failed; missing column integration_connections.external_account_type"
        )


def run_preflight(connection, schema: str | None = "public") -> str:
    revisions = _get_alembic_revisions(connection, schema=schema)
    if revisions == [TARGET_REVISION]:
        _verify_004_objects(connection, schema=schema)
        return "already_applied"

    if revisions != [EXPECTED_PREVIOUS_REVISION]:
        raise RuntimeError(
            f"Unexpected Alembic revision {revisions!r}. "
            f"Expected [{EXPECTED_PREVIOUS_REVISION!r}] or [{TARGET_REVISION!r}]."
        )

    inspector = inspect(connection)
    existing = set(inspector.get_table_names(schema=schema))
    missing_prereqs = sorted(PROJECT_OPERATION_TABLES - existing)
    if missing_prereqs:
        raise RuntimeError(
            "Prerequisite project-operation tables are missing: "
            + ", ".join(missing_prereqs)
        )

    already_present_tables = sorted(NEW_TABLES_004 & existing)
    if already_present_tables:
        raise RuntimeError(
            "Partial migration 004 state detected; tables already exist: "
            + ", ".join(already_present_tables)
        )

    conn_cols = {
        col["name"]
        for col in inspector.get_columns("integration_connections", schema=schema)
    }
    if "external_account_type" in conn_cols:
        raise RuntimeError(
            "Partial migration 004 state detected; "
            "integration_connections.external_account_type already exists."
        )

    return "ready"


def run_post_verify(connection, schema: str | None = "public") -> None:
    revisions = _get_alembic_revisions(connection, schema=schema)
    if revisions != [TARGET_REVISION]:
        raise RuntimeError(
            f"Expected final Alembic revision [{TARGET_REVISION!r}], found {revisions!r}."
        )
    _verify_004_objects(connection, schema=schema)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preflight and verify migration 004_github_integration.")
    parser.add_argument(
        "--mode",
        choices=("preflight", "verify"),
        default="preflight",
    )
    args = parser.parse_args(argv)

    url_value = os.getenv("ALEMBIC_DATABASE_URL", "")
    expected_host = os.getenv("EXPECTED_DATABASE_HOST", "")
    url = validate_database_target(url_value, expected_host)

    engine = create_engine(
        url_value.strip(),
        pool_pre_ping=True,
        connect_args={"sslmode": "require", "connect_timeout": 8},
    )
    with engine.connect() as connection:
        if args.mode == "preflight":
            status = run_preflight(connection, schema="public")
            github_output = os.getenv("GITHUB_OUTPUT", "").strip()
            if github_output:
                with open(github_output, "a", encoding="utf-8") as handle:
                    handle.write(f"migration_status={status}\n")
            if status == "already_applied":
                print(
                    f"Database {url.host}:{url.port or 5432}/{url.database} is already at "
                    f"{TARGET_REVISION}; no migration required."
                )
            else:
                print(
                    f"Migration 004 preflight passed for {url.host}:{url.port or 5432}/{url.database}; "
                    f"current revision is {EXPECTED_PREVIOUS_REVISION}."
                )
        else:
            run_post_verify(connection, schema="public")
            print(
                f"Migration 004 verification passed for {url.host}:{url.port or 5432}/{url.database}; "
                f"revision={TARGET_REVISION}, tables and columns verified."
            )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"Migration 004 check refused: {exc}", file=sys.stderr)
        raise SystemExit(2)

