from contextlib import contextmanager
import os

import pytest
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool
from sqlalchemy import create_engine, literal, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.db.identity import (
    IdentityConnectionPool,
    checkpoint_user_identity,
    set_connection_user_id,
)
from app.db.session import set_session_user_id


POSTGRES_TEST_URL = os.getenv("PAGETRAIL_TEST_POSTGRES_URL")


def test_checkpoint_pool_uses_invocation_identity_and_clears_it(monkeypatch):
    executed_parameters = []

    class FakeConnection:
        @contextmanager
        def transaction(self):
            yield self

        def execute(self, _statement, parameters):
            executed_parameters.append(parameters)

    fake_connection = FakeConnection()

    @contextmanager
    def fake_checkout(_pool, timeout=None):
        yield fake_connection

    monkeypatch.setattr(ConnectionPool, "connection", fake_checkout)
    pool = IdentityConnectionPool.__new__(IdentityConnectionPool)

    with checkpoint_user_identity(101):
        with pool.connection():
            pass
    with pool.connection():
        pass

    assert executed_parameters == [("101",), ("",)]


@pytest.fixture(scope="module")
def postgres_engine():
    if not POSTGRES_TEST_URL:
        pytest.skip("PAGETRAIL_TEST_POSTGRES_URL is not configured.")

    test_engine = create_engine(
        POSTGRES_TEST_URL,
        pool_size=1,
        max_overflow=0,
    )
    try:
        with test_engine.connect() as connection:
            role = connection.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            ).one()
            assert role[1] is False
            assert role[2] is False
            protected_tables = connection.execute(
                text(
                    """
                    SELECT c.relname, pg_get_userbyid(c.relowner),
                           c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_catalog.pg_class AS c
                    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname IN (
                          'users', 'conversations', 'rag_documents',
                          'checkpoints', 'checkpoint_blobs', 'checkpoint_writes'
                      )
                    """
                )
            ).all()
            expected_tables = {
                "users",
                "conversations",
                "rag_documents",
                "checkpoints",
                "checkpoint_blobs",
                "checkpoint_writes",
            }
            assert {row[0] for row in protected_tables} == expected_tables
            for table in protected_tables:
                assert table[1] != role[0]
                assert table[2] is True
                assert table[3] is True
            assert connection.execute(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'public.checkpoint_migrations', 'SELECT')"
                )
            ).scalar_one() is False
            assert connection.execute(
                text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
            ).scalar_one() is False
        yield test_engine
    finally:
        test_engine.dispose()


def test_postgres_rls_identity_and_pool_reset(postgres_engine):
    test_sessions = sessionmaker(bind=postgres_engine, autoflush=False)
    observed_backend_pids = []

    with test_sessions() as session:
        set_session_user_id(session, 101)
        observed_backend_pids.append(
            session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        )
        assert session.execute(
            text("SELECT name FROM public.conversations ORDER BY id")
        ).scalars().all() == ["User A fixture"]
        assert session.execute(
            text(
                "UPDATE public.conversations SET name = 'forbidden' "
                "WHERE id = 202"
            )
        ).rowcount == 0
        assert session.execute(
            text("DELETE FROM public.conversations WHERE id = 202")
        ).rowcount == 0
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "INSERT INTO public.conversations "
                    "(id, thread_id, user_id, name) "
                    "VALUES (303, 'rls-test-forbidden', 202, 'forbidden')"
                )
            )
        session.rollback()

    with postgres_engine.connect() as connection:
        backend_pid, identity = connection.execute(
            text(
                "SELECT pg_backend_pid(), "
                "current_setting('app.user_id', true)"
            )
        ).one()
        observed_backend_pids.append(backend_pid)
        assert identity in (None, "")

    with test_sessions() as session:
        set_session_user_id(session, 202)
        observed_backend_pids.append(
            session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        )
        assert session.execute(
            text("SELECT name FROM public.conversations ORDER BY id")
        ).scalars().all() == ["User B fixture"]
        session.commit()

    with postgres_engine.connect() as connection:
        backend_pid, identity = connection.execute(
            text(
                "SELECT pg_backend_pid(), "
                "current_setting('app.user_id', true)"
            )
        ).one()
        observed_backend_pids.append(backend_pid)
        assert identity in (None, "")

    with test_sessions() as session:
        set_session_user_id(session, 101)
        session.execute(text("SELECT 1"))
        backend_pid = session.execute(
            text("SELECT pg_backend_pid()")
        ).scalar_one()
        session.rollback()
        observed_backend_pids.append(backend_pid)

    with postgres_engine.connect() as connection:
        backend_pid, identity = connection.execute(
            text(
                "SELECT pg_backend_pid(), "
                "current_setting('app.user_id', true)"
            )
        ).one()
        observed_backend_pids.append(backend_pid)
        assert identity in (None, "")

    with test_sessions() as session:
        assert session.execute(
            text("SELECT count(*) FROM public.conversations")
        ).scalar_one() == 0
        session.commit()

    assert len(set(observed_backend_pids)) == 1


def test_postgres_rag_queries_use_rls_identity(postgres_engine, monkeypatch):
    from types import SimpleNamespace

    from app.services import rag

    vector = [0.0] * rag.EMBEDDING_DIM
    monkeypatch.setattr(rag, "engine", postgres_engine)
    monkeypatch.setattr(
        rag,
        "_get_embeddings",
        lambda: SimpleNamespace(embed_query=lambda _query: vector),
    )
    comparator_type = type(rag.rag_documents.c.embedding_vector.comparator)
    monkeypatch.setattr(
        comparator_type,
        "cosine_distance",
        lambda self, _other: literal(0.0),
    )

    with postgres_engine.begin() as connection:
        set_connection_user_id(connection, 101)
        assert connection.execute(
            select(rag.rag_documents.c.content).order_by(rag.rag_documents.c.id)
        ).scalars().all() == ["A private document"]

    own_documents = rag.retrieve_documents(
        "private document",
        "rls-test-thread-a",
        101,
    )
    other_documents = rag.retrieve_documents(
        "private document",
        "rls-test-thread-b",
        101,
    )
    assert [item["content"] for item in own_documents] == ["A private document"]
    assert other_documents == "No relevant documents found."


def test_checkpoint_pool_applies_identity_inside_each_transaction():
    if not POSTGRES_TEST_URL:
        pytest.skip("PAGETRAIL_TEST_POSTGRES_URL is not configured.")

    from uuid import uuid4

    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    from app.api.routes.chat import build_checkpoint_thread_id

    parsed_url = make_url(POSTGRES_TEST_URL)
    conninfo_values = {
        "host": parsed_url.host,
        "port": parsed_url.port,
        "dbname": parsed_url.database,
        "user": parsed_url.username,
        "password": parsed_url.password,
        "sslmode": parsed_url.query.get("sslmode", "prefer"),
        "connect_timeout": 5,
    }
    conninfo = make_conninfo(
        **{
            key: value
            for key, value in conninfo_values.items()
            if value is not None
        }
    )
    pool = IdentityConnectionPool(
        conninfo=conninfo,
        min_size=1,
        max_size=1,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )
    try:
        pool.open(wait=True)
        checkpointer = PostgresSaver(pool)
        thread_a = build_checkpoint_thread_id(101, "rls-test-thread-a")
        config_a = {
            "configurable": {
                "thread_id": thread_a,
                "checkpoint_ns": "",
            }
        }
        checkpoint = empty_checkpoint()
        checkpoint["id"] = str(uuid4())

        with checkpoint_user_identity(101):
            checkpointer.put(
                config_a,
                checkpoint,
                {"source": "input", "step": 0, "writes": {}},
                {},
            )
            assert checkpointer.get_tuple(config_a) is not None

        with checkpoint_user_identity(202):
            assert checkpointer.get_tuple(config_a) is None

        with pool.connection() as connection:
            identity = connection.execute(
                "SELECT current_setting('app.user_id', true) AS identity"
            ).fetchone()["identity"]
            assert identity in (None, "")
    finally:
        pool.close()
