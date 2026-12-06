from sqlalchemy import create_engine, text
import pytest
from fastapi import HTTPException

from app.api.routes import health


def _sqlite_engine(*, include_revision_006_columns: bool):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        if include_revision_006_columns:
            conversation_columns = """
                id INTEGER PRIMARY KEY,
                thread_id TEXT,
                user_id INTEGER,
                name TEXT,
                context_type TEXT,
                project_id INTEGER,
                repository_id INTEGER,
                repository_full_name TEXT
            """
            message_columns = """
                id INTEGER PRIMARY KEY,
                thread_id TEXT,
                user_id INTEGER,
                role TEXT,
                content TEXT,
                metadata TEXT
            """
        else:
            conversation_columns = """
                id INTEGER PRIMARY KEY,
                thread_id TEXT,
                user_id INTEGER,
                name TEXT
            """
            message_columns = """
                id INTEGER PRIMARY KEY,
                thread_id TEXT,
                user_id INTEGER,
                role TEXT,
                content TEXT
            """

        connection.execute(
            text(f"CREATE TABLE conversations ({conversation_columns})")
        )
        connection.execute(
            text(f"CREATE TABLE chat_messages ({message_columns})")
        )
    return engine


def test_readiness_rejects_schema_missing_revision_006_columns(monkeypatch):
    test_engine = _sqlite_engine(include_revision_006_columns=False)
    monkeypatch.setattr(health, "DATABASE_CONFIGURED", True)
    monkeypatch.setattr(health, "engine", test_engine)

    try:
        with pytest.raises(HTTPException) as exc_info:
            health.readiness()

        assert exc_info.value.status_code == 503
        assert "006_assistant_context" in exc_info.value.detail
        assert "conversations.context_type" in exc_info.value.detail
        assert "chat_messages.metadata" in exc_info.value.detail
    finally:
        test_engine.dispose()


def test_readiness_accepts_schema_with_revision_006_columns(monkeypatch):
    test_engine = _sqlite_engine(include_revision_006_columns=True)
    monkeypatch.setattr(health, "DATABASE_CONFIGURED", True)
    monkeypatch.setattr(health, "engine", test_engine)

    try:
        assert health.readiness() == {"status": "ready", "database": "ok"}
    finally:
        test_engine.dispose()
