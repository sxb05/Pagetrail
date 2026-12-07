import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Connection, URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.identity import set_connection_user_id
from app.db.models import (
    ChatMessage,
    Conversation,
    LongTermMemory,
    Project,
    ProjectMember,
    Task,
    User,
)


def _looks_like_database_url(value: str) -> bool:
    stripped = value.strip()
    if stripped.startswith(("f\"", "f'", "F\"", "F'")):
        return False
    return stripped.startswith(("postgresql://", "postgres://", "postgresql+psycopg://"))


logger = logging.getLogger(__name__)


def _database_is_configured() -> bool:
    if settings.DATABASE_URL and _looks_like_database_url(settings.DATABASE_URL):
        return True
    return all(
        (
            settings.DATABASE_HOST,
            settings.DATABASE_NAME,
            settings.DATABASE_USERNAME,
            settings.DATABASE_PASSWORD,
        )
    )


DATABASE_CONFIGURED = _database_is_configured()


def _database_url() -> URL:
    if settings.DATABASE_URL and _looks_like_database_url(settings.DATABASE_URL):
        try:
            return make_url(settings.DATABASE_URL.strip()).set(
                drivername="postgresql+psycopg"
            )
        except Exception:
            logger.exception("DATABASE_URL could not be parsed")
    elif settings.DATABASE_URL:
        logger.error("DATABASE_URL is not a valid PostgreSQL URL")

    discrete_values = (
        settings.DATABASE_HOST,
        settings.DATABASE_NAME,
        settings.DATABASE_USERNAME,
        settings.DATABASE_PASSWORD,
    )
    if all(discrete_values):
        try:
            return URL.create(
                drivername="postgresql+psycopg",
                username=settings.DATABASE_USERNAME,
                password=settings.DATABASE_PASSWORD,
                host=settings.DATABASE_HOST,
                port=int(settings.DATABASE_PORT),
                database=settings.DATABASE_NAME,
            )
        except Exception:
            logger.exception("Discrete PostgreSQL settings are invalid")

    # Keep FastAPI import/liveness independent of DB configuration. Readiness
    # explicitly returns 503 and application DB operations fail with a bounded
    # local connection attempt rather than preventing the web listener binding.
    logger.error(
        "Database configuration is missing or invalid; "
        "the application will start but database readiness will fail."
    )
    return URL.create(
        drivername="postgresql+psycopg",
        host="127.0.0.1",
        port=5432,
        database="pagetrail_unconfigured",
    )


database_url = _database_url()


def _database_admin_url() -> URL:
    if not settings.DATABASE_ADMIN_URL:
        # Compatibility fallback; set a distinct admin URL for schema changes
        # when the runtime role is configured with least privilege.
        return database_url

    admin_value = settings.DATABASE_ADMIN_URL.strip()
    if not _looks_like_database_url(admin_value):
        logger.error(
            "DATABASE_ADMIN_URL is invalid; falling back to DATABASE_URL. "
            "Configure a valid admin URL before running schema initialization."
        )
        return database_url

    try:
        return make_url(admin_value).set(drivername="postgresql+psycopg")
    except Exception:
        logger.exception("DATABASE_ADMIN_URL could not be parsed")
        return database_url


def _connect_args_for(url: URL) -> dict:
    # Bound connection establishment so health checks and API requests do not
    # hang indefinitely when the hosted PostgreSQL service is unreachable.
    # Disable psycopg3 automatic prepared statements so Supabase session/transaction
    # poolers never fail with DuplicatePreparedStatement.
    args: dict[str, object] = {"connect_timeout": 8, "prepare_threshold": 0}
    if url.host and url.host not in {"localhost", "127.0.0.1"}:
        args["sslmode"] = "require"
    return args


admin_database_url = _database_admin_url()

# Ordinary application queries use this engine.
# Sized for concurrent dashboard/chat queries without exhausting Supabase pooler limits.
engine = create_engine(
    database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    pool_timeout=15,
    pool_recycle=300,
    connect_args=_connect_args_for(database_url),
)

# Schema initialization and migrations use this engine.
admin_engine = create_engine(
    admin_database_url,
    pool_pre_ping=True,
    pool_size=1,
    max_overflow=0,
    pool_timeout=5,
    pool_recycle=1800,
    connect_args=_connect_args_for(admin_database_url),
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


@event.listens_for(Session, "after_begin")
def _set_transaction_user_identity(
    session: Session,
    _transaction: object,
    connection: Connection,
) -> None:
    set_connection_user_id(
        connection,
        session.info.get("app_user_id"),
    )


def set_session_user_id(session: Session, user_id: int | None) -> None:
    if user_id is not None and (
        isinstance(user_id, bool)
        or not isinstance(user_id, int)
        or user_id < 1
    ):
        raise ValueError("Database user identity must be a positive integer.")

    session.info["app_user_id"] = user_id
    if session.in_transaction():
        set_connection_user_id(session.connection(), user_id)



def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    """Backward-compatible explicit development wrapper for Alembic."""
    if os.getenv("PAGETRAIL_ALLOW_LEGACY_INIT", "").strip().lower() not in {"1", "true", "yes", "on"}:
        raise RuntimeError(
            "Legacy initialization requires PAGETRAIL_ALLOW_LEGACY_INIT=true "
            "and is only available for development databases."
        )
    migration_url = os.getenv("ALEMBIC_DATABASE_URL", "").strip()
    if not migration_url:
        raise RuntimeError("ALEMBIC_DATABASE_URL is required; runtime DATABASE_URL is never used.")
    url = make_url(migration_url)
    if url.get_backend_name() not in {"postgresql", "postgres"}:
        raise RuntimeError("ALEMBIC_DATABASE_URL must use PostgreSQL.")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(
            "Legacy initialization is development-only and refuses remote hosts."
        )
    repo_root = Path(__file__).resolve().parents[3]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(repo_root / "backend" / "alembic.ini"),
            "upgrade",
            "head",
        ],
        cwd=repo_root,
        env={**os.environ, "PYTHONPATH": str(repo_root / "backend")},
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Development Alembic migration failed.")


def create_update_convo(
    thread_id: str, user_id: int, first_message: str, name: str = "New Conversation"
) -> bool:
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        conversation = session.query(Conversation).filter_by(thread_id=thread_id).first()
        if conversation:
            if conversation.user_id != user_id:
                return False
            conversation.name = name
            conversation.updated_at = datetime.utcnow().isoformat()
        else:
            conversation = Conversation(thread_id=thread_id, user_id=user_id, name=name)
            session.add(conversation)
        session.commit()
        return True
    except Exception as e:
        session.rollback()
        raise e
    finally:
        session.close()


def conversation_belongs_to_user(thread_id: str, user_id: int) -> bool:
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        return (
            session.query(Conversation)
            .filter_by(thread_id=thread_id, user_id=user_id)
            .first()
            is not None
        )
    finally:
        session.close()


def list_conversations(user_id: int):
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        conversations = (
            session.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .all()
        )
        return conversations
    except Exception as e:
        raise e
    finally:
        session.close()


def save_chat_message(
    thread_id: str,
    user_id: int,
    role: str,
    content: str,
    metadata: dict | None = None,
) -> bool:
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        conversation = (
            session.query(Conversation)
            .filter_by(thread_id=thread_id, user_id=user_id)
            .first()
        )
        if conversation is None:
            return False
        message = ChatMessage(
            thread_id=thread_id,
            user_id=user_id,
            role=role,
            content=content,
            message_metadata=metadata or {},
        )
        session.add(message)
        conversation.updated_at = datetime.utcnow().isoformat()
        session.commit()
        return True
    except Exception as e:
        session.rollback()
        raise e
    finally:
        session.close()


def save_memory(thread_id: str, user_id: int, content: str):
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        conversation = (
            session.query(Conversation)
            .filter(
                Conversation.thread_id == thread_id,
                Conversation.user_id == user_id,
            )
            .first()
        )

        if conversation is None:
            raise ValueError("Conversation not found or access denied.")

        memory = LongTermMemory(
            thread_id=thread_id,
            user_id=user_id,
            content=content,
        )

        session.add(memory)
        conversation.updated_at = datetime.utcnow().isoformat()
        session.commit()

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

def search_memory(thread_id: str, user_id: int, query: str):
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        memories = (
            session.query(LongTermMemory)
            .filter(
                LongTermMemory.thread_id == thread_id,
                LongTermMemory.user_id == user_id,
                LongTermMemory.content.contains(query),
            )
            .all()
        )
        return memories

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

def get_chat_history(thread_id: str, user_id: int):
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        messages = (
            session.query(ChatMessage)
            .filter(
                ChatMessage.thread_id == thread_id,
                ChatMessage.user_id == user_id,
            )
            .order_by(ChatMessage.created_at.asc())
            .all()
        )
        return messages
    except Exception as e:
        raise e
    finally:
        session.close()


def delete_conversation(thread_id: str, user_id: int) -> bool:
    session = SessionLocal()
    set_session_user_id(session, user_id)
    try:
        conversation = (
            session.query(Conversation)
            .filter_by(thread_id=thread_id, user_id=user_id)
            .first()
        )
        if conversation is None:
            return False
        session.delete(conversation)
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    print("Database connection OK")
