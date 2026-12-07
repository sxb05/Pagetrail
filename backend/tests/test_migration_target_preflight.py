import pytest

from scripts.verify_migration_target import (
    ASSISTANT_CONVERSATION_COLUMNS,
    BASELINE_TABLES,
    GITHUB_SYNC_TABLES,
    INTEGRATION_TABLES,
    PROJECT_OPERATION_TABLES,
    RAG_SCOPE_COLUMN_SPECS,
    RAG_SCOPE_FOREIGN_KEYS,
    RAG_SCOPE_REQUIRED_INDEXES,
    REVISION_ORDER,
    validate_revision_state,
)


def valid_schema_state(revision):
    rank = REVISION_ORDER[revision]
    tables = set(BASELINE_TABLES)
    if rank >= 2:
        tables |= PROJECT_OPERATION_TABLES
    if rank >= 4:
        tables |= INTEGRATION_TABLES
    if rank >= 5:
        tables |= GITHUB_SYNC_TABLES

    integration_columns = {"external_account_type"} if rank >= 4 else set()
    conversation_columns = set(ASSISTANT_CONVERSATION_COLUMNS) if rank >= 6 else set()
    chat_message_columns = {"metadata"} if rank >= 6 else set()
    rag_columns = {
        "id": ("character varying", False),
        "thread_id": ("character varying", rank >= 7),
        "content": ("text", False),
        "source": ("character varying", False),
        "embedding": ("text", False),
        "embedding_vector": ("USER-DEFINED", True),
    }
    if rank >= 7:
        for col_name, (col_type, nullable) in RAG_SCOPE_COLUMN_SPECS.items():
            sql_type = "integer" if col_type == "integer" else "character varying"
            rag_columns[col_name] = (sql_type, nullable)
    rag_indexes = set(RAG_SCOPE_REQUIRED_INDEXES) if rank >= 7 else set()
    rag_fks = set(RAG_SCOPE_FOREIGN_KEYS) if rank >= 7 else set()
    return (
        tables,
        integration_columns,
        conversation_columns,
        chat_message_columns,
        rag_columns,
        rag_indexes,
        rag_fks,
    )


@pytest.mark.parametrize("revision", list(REVISION_ORDER))
def test_preflight_accepts_known_revision_schema(revision):
    state = valid_schema_state(revision)

    validate_revision_state(revision, *state)


def test_preflight_rejects_unknown_revision():
    state = valid_schema_state("005_github_repository_sync")

    with pytest.raises(RuntimeError, match="Unknown Alembic revision"):
        validate_revision_state("007_unreviewed", *state)


def test_preflight_rejects_missing_github_sync_table():
    state = list(valid_schema_state("005_github_repository_sync"))
    state[0].remove("github_pull_requests")

    with pytest.raises(RuntimeError, match="missing tables"):
        validate_revision_state("005_github_repository_sync", *state)


def test_preflight_rejects_context_columns_before_revision_006():
    tables, integration_columns, _, _, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "005_github_repository_sync"
    )

    with pytest.raises(RuntimeError, match="exist before revision 006"):
        validate_revision_state(
            "005_github_repository_sync",
            tables,
            integration_columns,
            {"context_type"},
            set(),
            rag_cols,
            rag_idx,
            rag_fks,
        )


def test_preflight_rejects_incomplete_revision_006_schema():
    tables, integration_columns, conversation_columns, _, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "006_assistant_context"
    )

    with pytest.raises(RuntimeError, match="schema is incomplete"):
        validate_revision_state(
            "006_assistant_context",
            tables,
            integration_columns,
            conversation_columns - {"repository_id"},
            {"metadata"},
            rag_cols,
            rag_idx,
            rag_fks,
        )


def test_preflight_rejects_integration_column_before_revision_004():
    tables, _, conversation_columns, chat_message_columns, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "003_personal_organizations"
    )

    with pytest.raises(RuntimeError, match="external_account_type"):
        validate_revision_state(
            "003_personal_organizations",
            tables,
            {"external_account_type"},
            conversation_columns,
            chat_message_columns,
            rag_cols,
            rag_idx,
            rag_fks,
        )


def test_preflight_rejects_007_columns_before_revision_007():
    tables, integration_columns, conversation_columns, chat_message_columns, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "006_assistant_context"
    )
    rag_cols["project_id"] = ("integer", True)

    with pytest.raises(RuntimeError, match="exist before revision 007"):
        validate_revision_state(
            "006_assistant_context",
            tables,
            integration_columns,
            conversation_columns,
            chat_message_columns,
            rag_cols,
            rag_idx,
            rag_fks,
        )


def test_preflight_rejects_non_nullable_thread_id_at_revision_007():
    tables, integration_columns, conversation_columns, chat_message_columns, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "007_rag_scope"
    )
    rag_cols["thread_id"] = ("character varying", False)

    with pytest.raises(RuntimeError, match="thread_id must be nullable"):
        validate_revision_state(
            "007_rag_scope",
            tables,
            integration_columns,
            conversation_columns,
            chat_message_columns,
            rag_cols,
            rag_idx,
            rag_fks,
        )


def test_preflight_rejects_partial_007_missing_index_or_fk():
    tables, integration_columns, conversation_columns, chat_message_columns, rag_cols, rag_idx, rag_fks = valid_schema_state(
        "007_rag_scope"
    )

    with pytest.raises(RuntimeError, match="missing rag_documents indexes"):
        validate_revision_state(
            "007_rag_scope",
            tables,
            integration_columns,
            conversation_columns,
            chat_message_columns,
            rag_cols,
            rag_idx - {"ix_rag_documents_project_id"},
            rag_fks,
        )

    with pytest.raises(RuntimeError, match="missing rag_documents foreign keys"):
        validate_revision_state(
            "007_rag_scope",
            tables,
            integration_columns,
            conversation_columns,
            chat_message_columns,
            rag_cols,
            rag_idx,
            rag_fks - {("project_id", "projects", "id")},
        )
