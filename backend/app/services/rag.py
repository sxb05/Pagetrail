import json
import threading
from pathlib import Path
from typing import Any, List
from uuid import uuid4
from sqlalchemy import Column, ForeignKey, Integer, String, Table, Text, and_, delete, exists, insert, or_, select
from pgvector.sqlalchemy import Vector

from app.core.config import settings
from app.db.base import Base
from app.db.identity import set_connection_user_id
from app.db.session import engine, init_db
from app.db.models import Conversation, ProjectMember
from app.services.latency_metrics import measure_stage

_EMBED_BATCH_SIZE = 100
_MAX_INDEXED_CHARS = 500_000

_EMBEDDINGS_LOCK = threading.Lock()
_EMBEDDINGS_INSTANCE = None


def _create_embeddings():
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required for document embeddings.")

    # Import the Google integration only when ingestion or retrieval needs it.
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model="gemini-embedding-001",
        google_api_key=api_key,
    )


def _get_embeddings():
    global _EMBEDDINGS_INSTANCE
    if _EMBEDDINGS_INSTANCE is not None:
        return _EMBEDDINGS_INSTANCE
    with _EMBEDDINGS_LOCK:
        if _EMBEDDINGS_INSTANCE is None:
            _EMBEDDINGS_INSTANCE = _create_embeddings()
        return _EMBEDDINGS_INSTANCE


def _clear_embeddings_cache() -> None:
    global _EMBEDDINGS_INSTANCE
    with _EMBEDDINGS_LOCK:
        _EMBEDDINGS_INSTANCE = None


_get_embeddings.cache_clear = _clear_embeddings_cache  # type: ignore[attr-defined]
_get_embeddings.__wrapped__ = _create_embeddings  # type: ignore[attr-defined]


EMBEDDING_DIM = 3072

metadata = Base.metadata
rag_documents = Table(
    "rag_documents",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("thread_id", String(255), nullable=True, index=True),
    Column(
        "user_id",
        Integer,
        ForeignKey(
            "users.id",
            name="fk_rag_documents_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    ),
    Column(
        "project_id",
        Integer,
        ForeignKey(
            "projects.id",
            name="fk_rag_documents_project_id_projects",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    ),
    Column(
        "repository_id",
        Integer,
        ForeignKey(
            "integration_repositories.id",
            name="fk_rag_documents_repository_id_integration_repositories",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    ),
    Column("source_type", String(50), nullable=False, server_default="conversation_attachment", index=True),
    Column("source_id", String(255), nullable=True),
    Column("commit_sha", String(64), nullable=True, index=True),
    Column("content", Text, nullable=False),
    Column("source", String(255), nullable=False),
    Column("embedding", Text, nullable=False),
    Column("embedding_vector", Vector(EMBEDDING_DIM), nullable=True),
)


def init_rag_db() -> None:
    """Backward-compatible explicit development wrapper for Alembic."""
    init_db()


def read_pdf(file_path: str) -> str:
    """
    Read a PDF, DOCX, TXT, or MD file and return its text content.
    """
    path_obj = Path(file_path)
    suffix = path_obj.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        pdf_reader = PdfReader(path_obj)
        text = ""
        for page in pdf_reader.pages:
            text += (page.extract_text() or "") + "\n"
        return text
    if suffix == ".docx":
        import docx2txt

        return docx2txt.process(path_obj)
    if suffix in [".txt", ".md"]:
        return path_obj.read_text(encoding="utf-8", errors="ignore")

    raise ValueError(f"Unsupported file type: {suffix}, Please provide a PDF, DOCX, TXT, or MD file.")


def _embed_in_batches(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    embeddings_client = _get_embeddings()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), _EMBED_BATCH_SIZE):
        batch = texts[start : start + _EMBED_BATCH_SIZE]
        batch_vectors = embeddings_client.embed_documents(batch)
        for vector in batch_vectors:
            if len(vector) != EMBEDDING_DIM:
                raise ValueError(f"Expected {EMBEDDING_DIM} dimensions, received {len(vector)}")
        vectors.extend(batch_vectors)
    return vectors


def add_document_to_vector_store(
    file_path: str,
    thread_id: str,
    user_id: int,
    original_filename: str | None = None,
):
    """
    Read a conversation attachment, split it into chunks, and add it to the vector store.
    """
    from langchain_core.documents import Document
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    text = read_pdf(file_path)[:_MAX_INDEXED_CHARS]
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = text_splitter.split_text(text)
    source_name = (original_filename or Path(file_path).name)[:255]
    documents: List[Document] = [
        Document(
            page_content=chunk,
            metadata={"thread_id": thread_id, "source": source_name},
        )
        for chunk in chunks
    ]

    vectors = _embed_in_batches([document.page_content for document in documents])
    rows = [
        {
            "id": str(uuid4()),
            "thread_id": thread_id,
            "user_id": user_id,
            "project_id": None,
            "repository_id": None,
            "source_type": "conversation_attachment",
            "source_id": source_name,
            "commit_sha": None,
            "content": document.page_content,
            "source": document.metadata["source"],
            "embedding": json.dumps(vector),
            "embedding_vector": vector,
        }
        for document, vector in zip(documents, vectors)
    ]
    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        owner_id = connection.execute(
            select(Conversation.user_id).where(Conversation.thread_id == thread_id)
        ).scalar_one_or_none()
        if owner_id != user_id:
            raise ValueError("Conversation not found or access denied.")
        if rows:
            connection.execute(insert(rag_documents), rows)
    return {
        "filename": source_name,
        "num_chunks": len(chunks),
    }


def index_project_document(
    *,
    project_id: int,
    document_id: int,
    file_path: str,
    user_id: int,
    original_filename: str,
) -> dict[str, Any]:
    """
    Parse, chunk, embed, and store a project document in pgvector under project scope.
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    text = read_pdf(file_path)[:_MAX_INDEXED_CHARS]
    if not text.strip():
        raise ValueError("Document contains no extractable text.")

    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = text_splitter.split_text(text)
    if not chunks:
        raise ValueError("Document contains no extractable chunks.")

    source_name = original_filename[:255]
    vectors = _embed_in_batches(chunks)
    rows = [
        {
            "id": str(uuid4()),
            "thread_id": None,
            "user_id": user_id,
            "project_id": project_id,
            "repository_id": None,
            "source_type": "project_document",
            "source_id": str(document_id),
            "commit_sha": None,
            "content": chunk,
            "source": source_name,
            "embedding": json.dumps(vector),
            "embedding_vector": vector,
        }
        for chunk, vector in zip(chunks, vectors)
    ]

    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        connection.execute(
            delete(rag_documents).where(
                rag_documents.c.project_id == project_id,
                rag_documents.c.source_type == "project_document",
                rag_documents.c.source_id == str(document_id),
            )
        )
        connection.execute(insert(rag_documents), rows)

    return {
        "document_id": document_id,
        "filename": source_name,
        "num_chunks": len(chunks),
    }


def index_repository_snapshot_to_rag(
    *,
    project_id: int,
    repository_id: int,
    commit_sha: str,
    files: list[Any] | tuple[Any, ...],
    user_id: int,
) -> dict[str, Any]:
    """
    Chunk, embed, and persist bounded, redacted repository files tied to an exact commit SHA.
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        existing_ids = connection.execute(
            select(rag_documents.c.id).where(
                rag_documents.c.project_id == project_id,
                rag_documents.c.repository_id == repository_id,
                rag_documents.c.source_type == "repository_file",
                rag_documents.c.commit_sha == commit_sha,
            )
        ).scalars().all()
        if existing_ids:
            return {
                "repository_id": repository_id,
                "commit_sha": commit_sha,
                "num_chunks": len(existing_ids),
                "already_indexed": True,
            }

    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)
    chunk_entries: list[tuple[str, str]] = []
    for repo_file in files:
        content = getattr(repo_file, "content", "") or ""
        path = str(getattr(repo_file, "path", "") or "")
        if not content.strip() or not path:
            continue
        for chunk in text_splitter.split_text(content):
            chunk_entries.append((path[:255], chunk))

    if not chunk_entries:
        return {
            "repository_id": repository_id,
            "commit_sha": commit_sha,
            "num_chunks": 0,
            "already_indexed": False,
        }

    vectors = _embed_in_batches([chunk for _, chunk in chunk_entries])
    rows = [
        {
            "id": str(uuid4()),
            "thread_id": None,
            "user_id": user_id,
            "project_id": project_id,
            "repository_id": repository_id,
            "source_type": "repository_file",
            "source_id": path,
            "commit_sha": commit_sha[:64],
            "content": chunk,
            "source": path,
            "embedding": json.dumps(vector),
            "embedding_vector": vector,
        }
        for (path, chunk), vector in zip(chunk_entries, vectors)
    ]

    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        connection.execute(
            delete(rag_documents).where(
                rag_documents.c.project_id == project_id,
                rag_documents.c.repository_id == repository_id,
                rag_documents.c.source_type == "repository_file",
            )
        )
        connection.execute(insert(rag_documents), rows)

    return {
        "repository_id": repository_id,
        "commit_sha": commit_sha,
        "num_chunks": len(rows),
        "already_indexed": False,
    }


def retrieve_scoped_documents(
    query: str,
    *,
    thread_id: str,
    user_id: int,
    context_type: str = "personal",
    project_id: int | None = None,
    repository_id: int | None = None,
    k: int = 5,
):
    """
    Retrieve top-k relevant chunks using pgvector with SQL scope filters applied before ranking.
    """
    if context_type == "personal":
        scope_filter = and_(
            rag_documents.c.thread_id == thread_id,
            Conversation.__table__.c.user_id == user_id,
            or_(
                rag_documents.c.source_type == "conversation_attachment",
                rag_documents.c.source_type.is_(None),
            ),
        )
    elif context_type == "project":
        if project_id is None:
            raise ValueError("Project scope requires a project_id.")
        is_project_member = exists(
            select(1).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        scope_filter = and_(
            is_project_member,
            or_(
                and_(
                    rag_documents.c.thread_id == thread_id,
                    Conversation.__table__.c.user_id == user_id,
                ),
                and_(
                    rag_documents.c.project_id == project_id,
                    rag_documents.c.source_type == "project_document",
                ),
            ),
        )
    elif context_type == "repository":
        if project_id is None or repository_id is None:
            raise ValueError("Repository scope requires project_id and repository_id.")
        is_project_member = exists(
            select(1).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        scope_filter = and_(
            is_project_member,
            or_(
                and_(
                    rag_documents.c.thread_id == thread_id,
                    Conversation.__table__.c.user_id == user_id,
                ),
                and_(
                    rag_documents.c.project_id == project_id,
                    rag_documents.c.source_type == "project_document",
                ),
                and_(
                    rag_documents.c.project_id == project_id,
                    rag_documents.c.repository_id == repository_id,
                    rag_documents.c.source_type.in_(["repository_file", "repository_scan"]),
                ),
            ),
        )
    else:
        raise ValueError(f"Unsupported retrieval context_type: {context_type}")

    conversations = Conversation.__table__
    scoped_from = rag_documents.outerjoin(
        conversations,
        rag_documents.c.thread_id == conversations.c.thread_id,
    )
    eligible_documents = (
        select(rag_documents.c.id)
        .select_from(scoped_from)
        .where(
            scope_filter,
            rag_documents.c.embedding_vector.is_not(None),
        )
        .limit(1)
    )

    # Embedding calls are external and comparatively expensive. Avoid making
    # one for ordinary chats or scopes that have no retrievable vector chunks.
    with measure_stage("rag_retrieval"):
        with engine.connect() as connection:
            set_connection_user_id(connection, user_id)
            has_eligible_documents = connection.execute(eligible_documents).first() is not None

        if not has_eligible_documents:
            return "No relevant documents found."

        with measure_stage("embedding_generation"):
            query_vector = _get_embeddings().embed_query(query)
        if len(query_vector) != EMBEDDING_DIM:
            raise ValueError(
                f"Expected {EMBEDDING_DIM} dimensions, "
                f"received {len(query_vector)}"
            )

    distance = rag_documents.c.embedding_vector.cosine_distance(
        query_vector
    ).label("distance")

    statement = (
        select(
            rag_documents.c.id,
            rag_documents.c.content,
            rag_documents.c.source,
            rag_documents.c.source_type,
            rag_documents.c.source_id,
            rag_documents.c.project_id,
            rag_documents.c.repository_id,
            rag_documents.c.commit_sha,
            distance,
        )
        .select_from(scoped_from)
        .where(
            scope_filter,
            rag_documents.c.embedding_vector.is_not(None),
        )
        .order_by(distance)
        .limit(max(1, min(k, 10)))
    )

    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        ranked_rows = connection.execute(statement).mappings().all()

    if not ranked_rows:
        return "No relevant documents found."

    return [
        {
            "chunk_index": index,
            "content": row["content"],
            "metadata": {
                "thread_id": thread_id,
                "source": row["source"],
                "source_type": row["source_type"] or "conversation_attachment",
                "source_id": row["source_id"],
                "project_id": row["project_id"],
                "repository_id": row["repository_id"],
                "commit_sha": row["commit_sha"],
            },
        }
        for index, row in enumerate(ranked_rows, start=1)
    ]


def retrieve_documents(
    query: str,
    thread_id: str,
    user_id: int,
    k: int = 5,
):
    """
    Retrieve the top-k relevant personal conversation document chunks using pgvector.
    """
    return retrieve_scoped_documents(
        query,
        thread_id=thread_id,
        user_id=user_id,
        context_type="personal",
        k=k,
    )
