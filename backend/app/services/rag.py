import json
import math
from pathlib import Path
from typing import List
from uuid import uuid4
from functools import lru_cache
from sqlalchemy import Column, MetaData, String, Table, Text, insert, select
from pgvector.sqlalchemy import Vector

from app.core.config import settings
# from app.core.paths import UPLOAD_DIR
from app.db.identity import set_connection_user_id
from app.db.session import admin_engine, engine, init_db
from app.db.models import Conversation

# UPLOAD_DIR.mkdir(exist_ok=True)

@lru_cache(maxsize=1)
def _get_embeddings():
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required for document embeddings.")

    # Import the Google integration only when ingestion or retrieval needs it.
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model="gemini-embedding-001",
        google_api_key=api_key,
    )

EMBEDDING_DIM = 3072

metadata = MetaData()
rag_documents = Table(
    "rag_documents",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("thread_id", String(255), nullable=False, index=True),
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
    Read a PDF file and return its text content.
    """
    file_path = Path(file_path)
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        pdf_reader = PdfReader(file_path)
        text = ""
        for page in pdf_reader.pages:
            text += (page.extract_text() or "") + "\n"
        return text
    if suffix == ".docx":
        import docx2txt

        text = docx2txt.process(file_path)
        return text
    if suffix in [".txt", ".md"]:
        return file_path.read_text(encoding="utf-8", errors="ignore")

    raise ValueError(f"Unsupported file type: {suffix}, Please provide a PDF, DOCX, TXT, or MD file.")


def add_document_to_vector_store(
    file_path: str,
    thread_id: str,
    user_id: int,
    original_filename: str | None = None,
):
    """
    Read a document, split it into chunks, and add it to the vector store.
    """
    from langchain_core.documents import Document
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    text = read_pdf(file_path)
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = text_splitter.split_text(text)
    source_name = original_filename or Path(file_path).name
    documents: List[Document] = [
        Document(
            page_content=chunk,
            metadata={"thread_id": thread_id, "source": source_name},
        )
        for chunk in chunks
    ]

    vectors = _get_embeddings().embed_documents(
        [document.page_content for document in documents]
    )

    rows = []

    for document, vector in zip(documents, vectors):
        if len(vector) != 3072:
            raise ValueError(
                f"Expected 3072 dimensions, received {len(vector)}"
            )

        rows.append(
            {
                "id": str(uuid4()),
                "thread_id": thread_id,
                "content": document.page_content,
                "source": document.metadata["source"],
                "embedding": json.dumps(vector),  # Keep existing JSON storage
                "embedding_vector": vector,       # New pgvector storage
            }
        )
    with engine.begin() as connection:
        set_connection_user_id(connection, user_id)
        owner_id = connection.execute(
            select(Conversation.user_id).where(Conversation.thread_id == thread_id)
        ).scalar_one_or_none()
        if owner_id != user_id:
            raise ValueError("Conversation not found or access denied.")
        connection.execute(insert(rag_documents), rows)
    return {
        "filename": source_name,
        "num_chunks": len(chunks),
    }


def retrieve_documents(
    query: str,
    thread_id: str,
    user_id: int,
    k: int = 5,
):
    """
    Retrieve the top-k relevant document chunks using pgvector.
    Print retrieval results temporarily for local evaluation.
    """
    query_vector = _get_embeddings().embed_query(query)

    if len(query_vector) != EMBEDDING_DIM:
        raise ValueError(
            f"Expected {EMBEDDING_DIM} dimensions, "
            f"received {len(query_vector)}"
        )

    distance = rag_documents.c.embedding_vector.cosine_distance(
        query_vector
    ).label("distance")

    conversations = Conversation.__table__

    statement = (
        select(
            rag_documents.c.id,
            rag_documents.c.content,
            rag_documents.c.source,
            distance,
        )
        .select_from(
            rag_documents.join(
                conversations,
                rag_documents.c.thread_id == conversations.c.thread_id,
            )
        )
        .where(
            rag_documents.c.thread_id == thread_id,
            conversations.c.user_id == user_id,
            rag_documents.c.embedding_vector.is_not(None),
        )
        .order_by(distance)
        .limit(max(1, k))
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
            },
        }
        for index, row in enumerate(ranked_rows, start=1)
    ]
