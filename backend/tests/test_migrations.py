import os

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData

from app.db.base import Base
from app.db import models as _models  # noqa: F401
from app.services.rag import rag_documents


def test_all_sqlalchemy_application_tables_are_registered():
    expected = {
        "users",
        "conversations",
        "chat_messages",
        "long_term_memory",
        "organizations",
        "organization_members",
        "projects",
        "project_members",
        "tasks",
        "milestones",
        "task_dependencies",
        "project_documents",
        "meeting_notes",
        "agent_runs",
        "agent_approvals",
        "agent_events",
        "agent_artifacts",
        "agent_schedules",
        "integration_connections",
        "integration_repositories",
        "integration_install_states",
        "github_repository_sync_states",
        "github_sync_runs",
        "github_issues",
        "github_pull_requests",
        "github_commits",
        "github_pull_request_reviews",
        "audit_logs",
    }
    assert expected.issubset(set(Base.metadata.tables))
    assert {
        "context_type",
        "project_id",
        "repository_id",
        "repository_full_name",
    }.issubset(Base.metadata.tables["conversations"].columns.keys())
    assert "metadata" in Base.metadata.tables["chat_messages"].columns
    task_table = Base.metadata.tables["tasks"]
    assert any(
        constraint.name == "uq_tasks_id_project"
        for constraint in task_table.constraints
    )


def test_alembic_chain_has_one_head_and_rag_table_is_known():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    config = Config(os.path.join(repo_root, "backend", "alembic.ini"))
    script = ScriptDirectory.from_config(config)

    heads = script.get_heads()
    assert heads == ["007_rag_scope"]
    assert all(len(revision.revision) <= 32 for revision in script.walk_revisions())
    assert rag_documents.name == "rag_documents"
    assert Base.metadata.tables["task_dependencies"].constraints


def test_rag_scope_foreign_keys_match_revision_007():
    # Mirror backend/alembic/env.py: copy application tables first, then the
    # separately declared RAG table into the same metadata collection.
    target_metadata = MetaData()
    assert rag_documents.metadata is Base.metadata
    for table in Base.metadata.tables.values():
        table.to_metadata(target_metadata)

    expected = {
        "fk_rag_documents_user_id_users": ("user_id", "users.id", "CASCADE"),
        "fk_rag_documents_project_id_projects": ("project_id", "projects.id", "CASCADE"),
        "fk_rag_documents_repository_id_integration_repositories": (
            "repository_id",
            "integration_repositories.id",
            "CASCADE",
        ),
    }
    rag_table = target_metadata.tables["rag_documents"]
    actual = {}
    for constraint in rag_table.foreign_key_constraints:
        if constraint.name in expected:
            assert len(constraint.elements) == 1
            foreign_key = constraint.elements[0]
            actual[constraint.name] = (
                foreign_key.parent.name,
                foreign_key.target_fullname,
                foreign_key.ondelete,
            )

    assert actual == expected


def test_migration_004_target_validation():
    import pytest
    from scripts.verify_migration_004 import validate_database_target

    url = validate_database_target(
        "postgresql+psycopg://user:pass@db.example.com:5432/postgres",
        "db.example.com",
    )
    assert url.host == "db.example.com"

    with pytest.raises(RuntimeError, match="host mismatch"):
        validate_database_target(
            "postgresql+psycopg://user:pass@wrong.example.com:5432/postgres",
            "db.example.com",
        )

    with pytest.raises(RuntimeError, match="PostgreSQL"):
        validate_database_target("sqlite:///local.db", "db.example.com")


def test_migration_004_preflight_and_post_verify():
    import pytest
    from sqlalchemy import create_engine, text
    from scripts.verify_migration_004 import run_post_verify, run_preflight
    from scripts.verify_migration_target import PROJECT_OPERATION_TABLES

    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(64) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('002_project_operations')"))
        with pytest.raises(RuntimeError, match="Unexpected Alembic revision"):
            run_preflight(conn, schema=None)

        conn.execute(text("UPDATE alembic_version SET version_num = '003_personal_organizations'"))
        with pytest.raises(RuntimeError, match="Prerequisite project-operation tables"):
            run_preflight(conn, schema=None)

        for table in PROJECT_OPERATION_TABLES:
            if table == "integration_connections":
                conn.execute(text("CREATE TABLE integration_connections (id INTEGER PRIMARY KEY)"))
            else:
                conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))

        assert run_preflight(conn, schema=None) == "ready"

        # Simulate migration 004 applied
        conn.execute(text("ALTER TABLE integration_connections ADD COLUMN external_account_type VARCHAR(50)"))
        conn.execute(text("CREATE TABLE integration_repositories (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE integration_install_states (id INTEGER PRIMARY KEY)"))
        conn.execute(text("UPDATE alembic_version SET version_num = '004_github_integration'"))

        assert run_preflight(conn, schema=None) == "already_applied"
        run_post_verify(conn, schema=None)


def test_migration_005_preflight_and_post_verify():
    from sqlalchemy import create_engine, text
    from scripts.verify_migration_005 import run_post_verify, run_preflight

    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(64) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('004_github_integration')"))

        for table in (
            "integration_connections",
            "integration_repositories",
            "integration_install_states",
        ):
            conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))

        assert run_preflight(conn, schema=None) == "ready"

        conn.execute(text("UPDATE alembic_version SET version_num = '005_github_repository_sync'"))
        for table in (
            "github_repository_sync_states",
            "github_sync_runs",
            "github_issues",
            "github_pull_requests",
            "github_commits",
            "github_pull_request_reviews",
        ):
            conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))

        assert run_preflight(conn, schema=None) == "already_applied"
        run_post_verify(conn, schema=None)
