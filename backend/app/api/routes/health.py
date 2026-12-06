import logging

from fastapi import APIRouter, HTTPException
from sqlalchemy import inspect, text

from app.db.session import DATABASE_CONFIGURED, engine

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

# Revision 006 adds these columns, which the current Conversation and
# ChatMessage ORM models select on every chat request. Check the schema rather
# than alembic_version: the production baseline may be intentionally un-stamped.
REQUIRED_APPLICATION_COLUMNS = {
    "conversations": {
        "context_type",
        "project_id",
        "repository_id",
        "repository_full_name",
    },
    "chat_messages": {"metadata"},
}


def _missing_application_columns(connection) -> list[str]:
    inspector = inspect(connection)
    missing: list[str] = []

    for table_name, required_columns in REQUIRED_APPLICATION_COLUMNS.items():
        if not inspector.has_table(table_name):
            missing.append(f"{table_name} (table missing)")
            continue

        actual_columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        missing.extend(
            f"{table_name}.{column_name}"
            for column_name in sorted(required_columns - actual_columns)
        )

    return missing


@router.get("/api/health")
@router.get("/health/live")
def liveness() -> dict[str, str]:
    """Confirm the web process is running; do not depend on external services."""
    return {"status": "ok"}


@router.get("/health/ready")
def readiness() -> dict[str, str]:
    """Check database connectivity and the schema required by this release."""
    if not DATABASE_CONFIGURED:
        raise HTTPException(
            status_code=503,
            detail="Database is not configured.",
        )

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            missing_columns = _missing_application_columns(connection)
    except Exception:
        logger.exception("Readiness check failed: PostgreSQL is unavailable")
        raise HTTPException(
            status_code=503,
            detail="Database is temporarily unavailable.",
        ) from None

    if missing_columns:
        missing = ", ".join(missing_columns)
        logger.error(
            "Readiness check failed: application schema is behind; missing %s",
            missing,
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "Database schema is behind this application release. "
                f"Missing: {missing}. Apply the controlled migration "
                "through 006_assistant_context."
            ),
        )

    return {"status": "ready", "database": "ok"}
