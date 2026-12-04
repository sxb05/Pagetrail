import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from scripts.verify_migration_004 import _get_alembic_revisions, validate_database_target  # noqa: E402


EXPECTED_PREVIOUS_REVISION = "004_github_integration"
TARGET_REVISION = "005_github_repository_sync"
PREREQ_004_TABLES = {
    "integration_connections",
    "integration_repositories",
    "integration_install_states",
}
NEW_TABLES_005 = {
    "github_repository_sync_states",
    "github_sync_runs",
    "github_issues",
    "github_pull_requests",
    "github_commits",
    "github_pull_request_reviews",
}


def _verify_005_tables(connection, schema: str | None = "public") -> None:
    existing = set(inspect(connection).get_table_names(schema=schema))
    missing = sorted(NEW_TABLES_005 - existing)
    if missing:
        raise RuntimeError(
            "Migration 005 verification failed; missing tables: " + ", ".join(missing)
        )


def run_preflight(connection, schema: str | None = "public") -> str:
    revisions = _get_alembic_revisions(connection, schema=schema)
    if revisions == [TARGET_REVISION]:
        _verify_005_tables(connection, schema=schema)
        return "already_applied"

    if revisions != [EXPECTED_PREVIOUS_REVISION]:
        raise RuntimeError(
            f"Unexpected Alembic revision {revisions!r}. "
            f"Expected [{EXPECTED_PREVIOUS_REVISION!r}] or [{TARGET_REVISION!r}]."
        )

    inspector = inspect(connection)
    existing = set(inspector.get_table_names(schema=schema))
    missing_prereqs = sorted(PREREQ_004_TABLES - existing)
    if missing_prereqs:
        raise RuntimeError(
            "Prerequisite GitHub integration tables are missing: "
            + ", ".join(missing_prereqs)
        )

    partial = sorted(NEW_TABLES_005 & existing)
    if partial:
        raise RuntimeError(
            "Partial migration 005 state detected; tables already exist: "
            + ", ".join(partial)
        )

    return "ready"


def run_post_verify(connection, schema: str | None = "public") -> None:
    revisions = _get_alembic_revisions(connection, schema=schema)
    if revisions != [TARGET_REVISION]:
        raise RuntimeError(
            f"Expected final Alembic revision [{TARGET_REVISION!r}], found {revisions!r}."
        )
    _verify_005_tables(connection, schema=schema)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preflight and verify migration 005_github_repository_sync."
    )
    parser.add_argument("--mode", choices=("preflight", "verify"), default="preflight")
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
                    f"Migration 005 preflight passed for {url.host}:{url.port or 5432}/{url.database}; "
                    f"current revision is {EXPECTED_PREVIOUS_REVISION}."
                )
        else:
            run_post_verify(connection, schema="public")
            print(
                f"Migration 005 verification passed for {url.host}:{url.port or 5432}/{url.database}; "
                f"revision={TARGET_REVISION}, synchronization tables verified."
            )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"Migration 005 check refused: {exc}", file=sys.stderr)
        raise SystemExit(2)

