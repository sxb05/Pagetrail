import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))


BASELINE_TABLES = {
    "users",
    "conversations",
    "chat_messages",
    "long_term_memory",
    "rag_documents",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
    "keep_alive_logs",
}

PROJECT_OPERATION_TABLES = {
    "organizations",
    "organization_members",
    "projects",
    "project_members",
    "milestones",
    "tasks",
    "task_dependencies",
    "project_documents",
    "meeting_notes",
    "agent_runs",
    "agent_approvals",
    "agent_events",
    "agent_artifacts",
    "agent_schedules",
    "integration_connections",
    "audit_logs",
}

INTEGRATION_TABLES = {
    "integration_repositories",
    "integration_install_states",
}

GITHUB_SYNC_TABLES = {
    "github_repository_sync_states",
    "github_sync_runs",
    "github_issues",
    "github_pull_requests",
    "github_commits",
    "github_pull_request_reviews",
}

REVISION_ORDER = {
    None: 0,
    "001_existing_production": 1,
    "002_project_operations": 2,
    "003_personal_organizations": 3,
    "004_github_integration": 4,
    "005_github_repository_sync": 5,
    "006_assistant_context": 6,
    "007_rag_scope": 7,
}

RAG_SCOPE_COLUMN_SPECS = {
    "user_id": ("integer", True),
    "project_id": ("integer", True),
    "repository_id": ("integer", True),
    "source_type": ("string", False),
    "source_id": ("string", True),
    "commit_sha": ("string", True),
}

RAG_SCOPE_COLUMNS = set(RAG_SCOPE_COLUMN_SPECS)

RAG_SCOPE_REQUIRED_INDEXES = {
    "ix_rag_documents_user_id",
    "ix_rag_documents_project_id",
    "ix_rag_documents_repository_id",
    "ix_rag_documents_source_type",
    "ix_rag_documents_commit_sha",
}

RAG_SCOPE_FOREIGN_KEYS = {
    ("user_id", "users", "id"),
    ("project_id", "projects", "id"),
    ("repository_id", "integration_repositories", "id"),
}

ASSISTANT_CONVERSATION_COLUMNS = {
    "context_type",
    "project_id",
    "repository_id",
    "repository_full_name",
}

BASELINE_COLUMNS = {
    "users": {"id", "username", "password_hash", "email", "google_sub"},
    "conversations": {"id", "thread_id", "user_id", "name", "created_at", "updated_at"},
    "chat_messages": {"id", "thread_id", "user_id", "role", "content", "created_at", "updated_at"},
    "long_term_memory": {"id", "thread_id", "user_id", "content", "created_at", "updated_at"},
    "rag_documents": {"id", "thread_id", "content", "source", "embedding", "embedding_vector"},
    "checkpoints": {"thread_id", "checkpoint_ns", "checkpoint_id", "parent_checkpoint_id", "type", "checkpoint", "metadata"},
    "checkpoint_blobs": {"thread_id", "checkpoint_ns", "channel", "version", "type", "blob"},
    "checkpoint_writes": {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx", "channel", "type", "blob", "task_path"},
    "checkpoint_migrations": {"v"},
    "keep_alive_logs": {"id", "pinged_at"},
}

BASELINE_COLUMN_SPECS = {
    "users": {
        "id": ("integer", False),
        "username": ("string", False),
        "password_hash": ("string", True),
        "email": ("string", True),
        "google_sub": ("string", True),
    },
    "conversations": {
        "id": ("integer", False),
        "thread_id": ("string", False),
        "user_id": ("integer", True),
        "name": ("string", False),
        "created_at": ("string", True),
        "updated_at": ("string", True),
    },
    "chat_messages": {
        "id": ("integer", False),
        "thread_id": ("string", False),
        "user_id": ("integer", True),
        "role": ("string", False),
        "content": ("text", False),
        "created_at": ("string", True),
        "updated_at": ("string", True),
    },
    "long_term_memory": {
        "id": ("integer", False),
        "thread_id": ("string", True),
        "user_id": ("integer", True),
        "content": ("text", False),
        "created_at": ("string", True),
        "updated_at": ("string", True),
    },
    "rag_documents": {
        "id": ("string", False),
        "thread_id": ("string", False),
        "content": ("text", False),
        "source": ("string", False),
        "embedding": ("text", False),
        "embedding_vector": ("vector", True),
    },
    "checkpoints": {
        "thread_id": ("text", False),
        "checkpoint_ns": ("text", False),
        "checkpoint_id": ("text", False),
        "parent_checkpoint_id": ("text", True),
        "type": ("text", True),
        "checkpoint": ("jsonb", False),
        "metadata": ("jsonb", False),
    },
    "checkpoint_blobs": {
        "thread_id": ("text", False),
        "checkpoint_ns": ("text", False),
        "channel": ("text", False),
        "version": ("text", False),
        "type": ("text", False),
        "blob": ("binary", True),
    },
    "checkpoint_writes": {
        "thread_id": ("text", False),
        "checkpoint_ns": ("text", False),
        "checkpoint_id": ("text", False),
        "task_id": ("text", False),
        "idx": ("integer", False),
        "channel": ("text", False),
        "type": ("text", True),
        "blob": ("binary", False),
        "task_path": ("text", False),
    },
    "checkpoint_migrations": {"v": ("integer", False)},
    "keep_alive_logs": {
        "id": ("bigint", False),
        "pinged_at": ("datetime", True),
    },
}

BASELINE_PRIMARY_KEYS = {
    "users": {"id"},
    "conversations": {"id"},
    "chat_messages": {"id"},
    "long_term_memory": {"id"},
    "rag_documents": {"id"},
    "checkpoints": {"thread_id", "checkpoint_ns", "checkpoint_id"},
    "checkpoint_blobs": {"thread_id", "checkpoint_ns", "channel", "version"},
    "checkpoint_writes": {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"},
    "checkpoint_migrations": {"v"},
    "keep_alive_logs": {"id"},
}

BASELINE_FOREIGN_KEYS = {
    "conversations": {("user_id", "users", "id")},
    "chat_messages": {("thread_id", "conversations", "thread_id"), ("user_id", "users", "id")},
    "long_term_memory": {("thread_id", "conversations", "thread_id"), ("user_id", "users", "id")},
}

BASELINE_UNIQUE_CONSTRAINTS = {
    "users": {("username",), ("email",), ("google_sub",)},
    "conversations": {("thread_id",)},
}

BASELINE_REQUIRED_INDEXES = {
    "users": {"ix_users_id", "ix_users_username"},
    "conversations": {"ix_conversations_id", "ix_conversations_user_id"},
    "chat_messages": {"ix_chat_messages_id", "ix_chat_messages_user_id"},
    "long_term_memory": {"ix_long_term_memory_id", "ix_long_term_memory_user_id"},
    "rag_documents": {"ix_rag_documents_thread_id"},
    "checkpoints": {"checkpoints_thread_id_idx"},
    "checkpoint_blobs": {"checkpoint_blobs_thread_id_idx"},
    "checkpoint_writes": {"checkpoint_writes_thread_id_idx"},
}


def type_matches(column_type, expected: str) -> bool:
    name = str(column_type).lower()
    class_name = column_type.__class__.__name__.lower()
    if expected == "integer":
        return "int" in name or "integer" in class_name
    if expected == "bigint":
        return "bigint" in name or "bigint" in class_name
    if expected == "string":
        return "varchar" in name or "character varying" in name or "string" in class_name
    if expected == "text":
        return "text" in name
    if expected == "vector":
        return "vector" in name
    if expected == "jsonb":
        return "jsonb" in name
    if expected == "binary":
        return "bytea" in name or "largebinary" in class_name
    if expected == "datetime":
        return "timestamp" in name or "datetime" in class_name
    return False



def validate_revision_state(
    current_revision: str | None,
    existing_tables: set[str],
    integration_connection_columns: set[str],
    conversation_columns: set[str],
    chat_message_columns: set[str],
    rag_document_columns: dict[str, tuple[str, bool]] | None = None,
    rag_document_indexes: set[str] | None = None,
    rag_document_foreign_keys: set[tuple[str, str, str]] | None = None,
) -> None:
    """Fail closed unless the live schema matches a known revision in 001–007."""
    if current_revision not in REVISION_ORDER:
        raise RuntimeError(
            f"Unknown Alembic revision {current_revision!r}; refusing migration."
        )

    rank = REVISION_ORDER[current_revision]
    expected_managed_tables: set[str] = set()
    if rank >= 2:
        expected_managed_tables |= PROJECT_OPERATION_TABLES
    if rank >= 4:
        expected_managed_tables |= INTEGRATION_TABLES
    if rank >= 5:
        expected_managed_tables |= GITHUB_SYNC_TABLES

    all_managed_tables = (
        PROJECT_OPERATION_TABLES | INTEGRATION_TABLES | GITHUB_SYNC_TABLES
    )
    actual_managed_tables = existing_tables & all_managed_tables
    missing_tables = sorted(expected_managed_tables - actual_managed_tables)
    unexpected_tables = sorted(actual_managed_tables - expected_managed_tables)
    if missing_tables or unexpected_tables:
        details = []
        if missing_tables:
            details.append("missing tables: " + ", ".join(missing_tables))
        if unexpected_tables:
            details.append("unexpected tables for this revision: " + ", ".join(unexpected_tables))
        raise RuntimeError(
            f"Database schema does not match Alembic revision {current_revision or 'unversioned baseline'}; "
            + "; ".join(details)
        )

    has_external_account_type = "external_account_type" in integration_connection_columns
    if has_external_account_type != (rank >= 4):
        raise RuntimeError(
            "integration_connections.external_account_type does not match "
            f"Alembic revision {current_revision or 'unversioned baseline'}."
        )

    actual_conversation_context = conversation_columns & ASSISTANT_CONVERSATION_COLUMNS
    has_message_metadata = "metadata" in chat_message_columns
    if rank >= 6:
        missing_context = sorted(ASSISTANT_CONVERSATION_COLUMNS - actual_conversation_context)
        if missing_context or not has_message_metadata:
            details = []
            if missing_context:
                details.append("missing conversations columns: " + ", ".join(missing_context))
            if not has_message_metadata:
                details.append("missing chat_messages.metadata")
            raise RuntimeError(
                "Revision 006 is recorded but its schema is incomplete: " + "; ".join(details)
            )
    elif actual_conversation_context or has_message_metadata:
        raise RuntimeError(
            "Revision 006 context columns exist before revision 006 is recorded; "
            "refusing to guess or stamp the database."
        )

    if rag_document_columns is not None:
        thread_spec = rag_document_columns.get("thread_id")
        if thread_spec is None:
            raise RuntimeError("rag_documents.thread_id is missing.")
        _, thread_nullable = thread_spec
        actual_scope_columns = set(rag_document_columns) & RAG_SCOPE_COLUMNS
        if rank >= 7:
            details = []
            if not thread_nullable:
                details.append("rag_documents.thread_id must be nullable at revision 007")
            for column_name, (expected_type, expected_nullable) in sorted(RAG_SCOPE_COLUMN_SPECS.items()):
                col_spec = rag_document_columns.get(column_name)
                if col_spec is None:
                    details.append(f"missing rag_documents.{column_name}")
                    continue
                actual_type, actual_nullable = col_spec
                if not type_matches(actual_type, expected_type):
                    details.append(f"rag_documents.{column_name} expected {expected_type}, got {actual_type}")
                if actual_nullable != expected_nullable:
                    details.append(
                        f"rag_documents.{column_name} expected {'nullable' if expected_nullable else 'not nullable'}"
                    )
            if rag_document_indexes is not None:
                missing_indexes = sorted(RAG_SCOPE_REQUIRED_INDEXES - rag_document_indexes)
                if missing_indexes:
                    details.append("missing rag_documents indexes: " + ", ".join(missing_indexes))
            if rag_document_foreign_keys is not None:
                missing_fks = sorted(RAG_SCOPE_FOREIGN_KEYS - rag_document_foreign_keys)
                if missing_fks:
                    details.append(
                        "missing rag_documents foreign keys: "
                        + ", ".join(f"{src}->{tbl}.{col}" for src, tbl, col in missing_fks)
                    )
            if details:
                raise RuntimeError(
                    "Revision 007 is recorded but its schema is incomplete: " + "; ".join(details)
                )
        else:
            if thread_nullable:
                raise RuntimeError(
                    "rag_documents.thread_id is nullable before revision 007 is recorded; "
                    "refusing to guess or stamp the database."
                )
            if actual_scope_columns:
                raise RuntimeError(
                    "Revision 007 rag_documents columns exist before revision 007 is recorded; "
                    "refusing to guess or stamp the database."
                )


def main() -> int:
    url_value = os.getenv("ALEMBIC_DATABASE_URL", "").strip()
    if not url_value:
        raise RuntimeError("ALEMBIC_DATABASE_URL is required")

    url = make_url(url_value)
    if url.get_backend_name() not in {"postgresql", "postgres"} or not url.host:
        raise RuntimeError("ALEMBIC_DATABASE_URL must be a PostgreSQL URL")
    expected_host = os.getenv("EXPECTED_DATABASE_HOST", "").strip().lower()

    if not expected_host:
        raise RuntimeError("EXPECTED_DATABASE_HOST is required")

    if url.host.strip().lower() != expected_host:
        raise RuntimeError(
            f"Database host mismatch: expected {expected_host}, "
            f"received {url.host}"
    )    

    engine = create_engine(url_value, pool_pre_ping=True, connect_args={"sslmode": "require", "connect_timeout": 5})
    with engine.connect() as connection:
        existing = set(inspect(connection).get_table_names(schema="public"))
        missing_baseline = sorted(BASELINE_TABLES - existing)
        if missing_baseline:
            raise RuntimeError(
                "Production baseline verification failed; missing tables: "
                + ", ".join(missing_baseline)
            )

        inspector = inspect(connection)
        missing_columns = []
        type_mismatches = []
        for table_name, required in BASELINE_COLUMN_SPECS.items():
            if table_name == "rag_documents":
                rag_catalog_columns = {
                    row.column_name: {
                        "nullable": row.is_nullable == "YES",
                        "type": row.data_type,
                    }
                    for row in connection.execute(
                        text(
                            """
                            SELECT column_name, is_nullable, data_type
                            FROM information_schema.columns
                            WHERE table_schema = 'public'
                              AND table_name = 'rag_documents'
                            """
                        )
                    )
                }
                missing = sorted(set(required) - set(rag_catalog_columns))
                if missing:
                    missing_columns.append(f"{table_name}({', '.join(missing)})")
                    continue
                for column_name, (expected_type, nullable) in required.items():
                    if expected_type == "vector" or column_name == "thread_id":
                        continue
                    catalog_column = rag_catalog_columns[column_name]
                    if catalog_column["nullable"] != nullable:
                        type_mismatches.append(
                            f"{table_name}.{column_name} expected "
                            f"{'nullable' if nullable else 'not nullable'}"
                        )
                continue
            actual = {
                column["name"]: column
                for column in inspector.get_columns(table_name, schema="public")
            }
            missing = sorted(set(required) - set(actual))
            if missing:
                missing_columns.append(f"{table_name}({', '.join(missing)})")
                continue
            for column_name, (expected_type, nullable) in required.items():
                column = actual[column_name]
                if expected_type == "vector":
                    if bool(column["nullable"]) != nullable:
                        type_mismatches.append(
                            f"{table_name}.{column_name} expected "
                            f"{'nullable' if nullable else 'not nullable'}"
                        )
                    continue
                if not type_matches(column["type"], expected_type):
                    type_mismatches.append(
                        f"{table_name}.{column_name} expected {expected_type}"
                    )
                if bool(column["nullable"]) != nullable:
                    type_mismatches.append(
                        f"{table_name}.{column_name} expected "
                        f"{'nullable' if nullable else 'not nullable'}"
                    )
        vector_type = connection.execute(
            text(
                """
                SELECT format_type(a.atttypid, a.atttypmod) AS actual_type
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname = 'rag_documents'
                  AND a.attname = 'embedding_vector'
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                """
            )
        ).scalar_one_or_none()
        if vector_type != "vector(3072)":
            type_mismatches.append(
                f"rag_documents.embedding_vector expected vector(3072), "
                f"found {vector_type or 'missing'}"
            )
        if missing_columns:
            raise RuntimeError(
                "Production baseline verification failed; missing columns: "
                + "; ".join(missing_columns)
            )
        if type_mismatches:
            raise RuntimeError(
                "Production baseline verification failed; mismatches: "
                + "; ".join(type_mismatches)
            )

        structural_mismatches = []
        for table_name, expected_pk in BASELINE_PRIMARY_KEYS.items():
            pk = inspector.get_pk_constraint(table_name, schema="public")
            if set(pk.get("constrained_columns", [])) != expected_pk:
                structural_mismatches.append(f"{table_name} primary key")
        for table_name, expected_fks in BASELINE_FOREIGN_KEYS.items():
            actual = {
                (
                    tuple(foreign_key["constrained_columns"]),
                    foreign_key["referred_table"],
                    tuple(foreign_key["referred_columns"]),
                )
                for foreign_key in inspector.get_foreign_keys(table_name, schema="public")
            }
            normalized_expected = {
                (
                    (source,),
                    referred_table,
                    (referred_column,),
                )
                for source, referred_table, referred_column in expected_fks
            }
            if not normalized_expected.issubset(actual):
                structural_mismatches.append(f"{table_name} foreign keys")
        for table_name, expected_uniques in BASELINE_UNIQUE_CONSTRAINTS.items():
            actual_uniques = {
                tuple(unique["column_names"])
                for unique in inspector.get_unique_constraints(table_name, schema="public")
            }
            actual_uniques.update(
                tuple(index["column_names"])
                for index in inspector.get_indexes(table_name, schema="public")
                if index["unique"]
            )
            if not expected_uniques.issubset(actual_uniques):
                structural_mismatches.append(f"{table_name} unique constraints")
        for table_name, expected_indexes in BASELINE_REQUIRED_INDEXES.items():
            actual_indexes = {
                index["name"]
                for index in inspector.get_indexes(table_name, schema="public")
            }
            if not expected_indexes.issubset(actual_indexes):
                structural_mismatches.append(f"{table_name} indexes")
        if structural_mismatches:
            raise RuntimeError(
                "Production baseline verification failed; mismatches: "
                + "; ".join(structural_mismatches)
            )

        current_revision = None
        if inspector.has_table("alembic_version", schema="public"):
            revisions = [
                row[0]
                for row in connection.execute(
                    text("SELECT version_num FROM public.alembic_version")
                ).all()
            ]
            if len(revisions) > 1:
                raise RuntimeError(
                    "Multiple Alembic heads are recorded; refusing migration."
                )
            current_revision = revisions[0] if revisions else None

        integration_columns = (
            {column["name"] for column in inspector.get_columns("integration_connections", schema="public")}
            if "integration_connections" in existing
            else set()
        )
        conversation_columns = {
            column["name"] for column in inspector.get_columns("conversations", schema="public")
        }
        chat_message_columns = {
            column["name"] for column in inspector.get_columns("chat_messages", schema="public")
        }
        rag_document_columns = {
            column_name: (info["type"], info["nullable"])
            for column_name, info in rag_catalog_columns.items()
        }
        rag_document_indexes = {
            index["name"]
            for index in inspector.get_indexes("rag_documents", schema="public")
            if index.get("name")
        }
        rag_document_foreign_keys = {
            (
                foreign_key["constrained_columns"][0],
                foreign_key["referred_table"],
                foreign_key["referred_columns"][0],
            )
            for foreign_key in inspector.get_foreign_keys("rag_documents", schema="public")
            if len(foreign_key.get("constrained_columns", [])) == 1
            and len(foreign_key.get("referred_columns", [])) == 1
        }
        validate_revision_state(
            current_revision,
            existing,
            integration_columns,
            conversation_columns,
            chat_message_columns,
            rag_document_columns=rag_document_columns,
            rag_document_indexes=rag_document_indexes,
            rag_document_foreign_keys=rag_document_foreign_keys,
        )

    revision_label = current_revision or "unversioned baseline"
    print(
        f"Migration preflight passed for {url.host}:{url.port or 5432}/{url.database}; "
        f"schema matches {revision_label} and can advance to 007_rag_scope."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"Migration preflight refused: {exc}", file=sys.stderr)
        raise SystemExit(2)
