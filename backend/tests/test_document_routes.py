import sys
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import chat as chat_route
from app.db import session as db_session
from app.db.base import Base
from app.db.models import Conversation, User
from app.schemas.auth import UserResponse
from app.services import rag


@pytest.fixture
def doc_test_env(monkeypatch):
    test_engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(bind=test_engine)
    rag.metadata.create_all(bind=test_engine)

    monkeypatch.setattr(db_session, "engine", test_engine)
    monkeypatch.setattr(rag, "engine", test_engine)

    TestSessionLocal = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
    )
    monkeypatch.setattr(db_session, "SessionLocal", TestSessionLocal)

    with TestSessionLocal() as db:
        user_a = User(username="user_alice", password_hash="hash-alice")
        user_b = User(username="user_bob", password_hash="hash-bob")
        db.add_all([user_a, user_b])
        db.flush()

        conv_a = Conversation(
            thread_id="thread-alice",
            user_id=user_a.id,
            name="Alice Convo",
        )
        conv_b = Conversation(
            thread_id="thread-bob",
            user_id=user_b.id,
            name="Bob Convo",
        )
        db.add_all([conv_a, conv_b])
        db.commit()

        # Insert documents for both users
        with test_engine.begin() as conn:
            conn.execute(
                insert(rag.rag_documents),
                [
                    {
                        "id": "doc-a1",
                        "thread_id": "thread-alice",
                        "content": "Alice doc content 1",
                        "source": "alice_notes.pdf",
                        "embedding": "[]",
                    },
                    {
                        "id": "doc-a2",
                        "thread_id": "thread-alice",
                        "content": "Alice doc content 2",
                        "source": "alice_notes.pdf",
                        "embedding": "[]",
                    },
                    {
                        "id": "doc-a3",
                        "thread_id": "thread-alice",
                        "content": "Alice summary content",
                        "source": "summary.txt",
                        "embedding": "[]",
                    },
                    {
                        "id": "doc-b1",
                        "thread_id": "thread-bob",
                        "content": "Bob secret content",
                        "source": "bob_secret.docx",
                        "embedding": "[]",
                    },
                ],
            )

        yield {
            "user_a": UserResponse(id=user_a.id, username=user_a.username),
            "user_b": UserResponse(id=user_b.id, username=user_b.username),
            "db": db,
        }

    rag.metadata.drop_all(bind=test_engine)
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def test_list_files_for_owner(doc_test_env):
    user_a = doc_test_env["user_a"]
    files = chat_route.list_files("thread-alice", user_a, db=doc_test_env["db"])
    filenames = {f["filename"] for f in files}
    assert filenames == {"alice_notes.pdf", "summary.txt"}

    # alice_notes.pdf has 2 chunks
    notes_file = next(f for f in files if f["filename"] == "alice_notes.pdf")
    assert notes_file["num_chunks"] == 2


def test_user_cannot_list_other_users_files(doc_test_env):
    user_a = doc_test_env["user_a"]
    with pytest.raises(HTTPException) as exc_info:
        chat_route.list_files("thread-bob", user_a, db=doc_test_env["db"])
    assert exc_info.value.status_code == 404


def test_delete_file_for_owner(doc_test_env):
    user_a = doc_test_env["user_a"]
    result = chat_route.delete_file("thread-alice", "summary.txt", user_a, db=doc_test_env["db"])
    assert result == {"deleted": True}

    remaining_files = chat_route.list_files("thread-alice", user_a, db=doc_test_env["db"])
    assert [f["filename"] for f in remaining_files] == ["alice_notes.pdf"]


def test_user_cannot_delete_other_users_file(doc_test_env):
    user_a = doc_test_env["user_a"]
    with pytest.raises(HTTPException) as exc_info:
        chat_route.delete_file("thread-bob", "bob_secret.docx", user_a, db=doc_test_env["db"])
    assert exc_info.value.status_code == 404

    # Bob's file still intact
    user_b = doc_test_env["user_b"]
    bob_files = chat_route.list_files("thread-bob", user_b, db=doc_test_env["db"])
    assert [f["filename"] for f in bob_files] == ["bob_secret.docx"]


def test_rag_document_write_uses_user_identity_and_checks_conversation_owner(
    doc_test_env,
    monkeypatch,
):
    class Document:
        def __init__(self, page_content, metadata):
            self.page_content = page_content
            self.metadata = metadata

    class TextSplitter:
        def __init__(self, chunk_size, chunk_overlap):
            self.chunk_size = chunk_size
            self.chunk_overlap = chunk_overlap

        def split_text(self, text):
            return [text]

    langchain_core = types.ModuleType("langchain_core")
    langchain_core.__path__ = []
    documents = types.ModuleType("langchain_core.documents")
    documents.Document = Document
    splitters = types.ModuleType("langchain_text_splitters")
    splitters.RecursiveCharacterTextSplitter = TextSplitter
    monkeypatch.setitem(sys.modules, "langchain_core", langchain_core)
    monkeypatch.setitem(sys.modules, "langchain_core.documents", documents)
    monkeypatch.setitem(sys.modules, "langchain_text_splitters", splitters)

    applied_identities = []
    vector = [0.0] * rag.EMBEDDING_DIM
    monkeypatch.setattr(rag, "read_pdf", lambda _path: "Alice's private document")
    monkeypatch.setattr(
        rag,
        "_get_embeddings",
        lambda: types.SimpleNamespace(
            embed_documents=lambda texts: [vector for _ in texts]
        ),
    )
    monkeypatch.setattr(
        rag,
        "set_connection_user_id",
        lambda _connection, user_id: applied_identities.append(user_id),
    )

    alice = doc_test_env["user_a"]
    result = rag.add_document_to_vector_store(
        "unused.txt",
        "thread-alice",
        user_id=alice.id,
        original_filename="alice.txt",
    )
    assert result["num_chunks"] == 1
    assert applied_identities == [alice.id]

    with rag.engine.connect() as connection:
        alice_documents = connection.execute(
            select(func.count())
            .select_from(rag.rag_documents)
            .where(rag.rag_documents.c.thread_id == "thread-alice")
        ).scalar_one()
        bob_documents = connection.execute(
            select(func.count())
            .select_from(rag.rag_documents)
            .where(rag.rag_documents.c.thread_id == "thread-bob")
        ).scalar_one()

    assert alice_documents == 4
    assert bob_documents == 1

    with pytest.raises(ValueError, match="access denied"):
        rag.add_document_to_vector_store(
            "unused.txt",
            "thread-bob",
            user_id=alice.id,
            original_filename="unauthorized.txt",
        )
    assert applied_identities == [alice.id, alice.id]

