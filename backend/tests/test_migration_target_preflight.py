import pytest

from scripts.verify_migration_target import (
    ASSISTANT_CONVERSATION_COLUMNS,
    BASELINE_TABLES,
    GITHUB_SYNC_TABLES,
    INTEGRATION_TABLES,
    PROJECT_OPERATION_TABLES,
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
    return tables, integration_columns, conversation_columns, chat_message_columns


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
    tables, integration_columns, _, _ = valid_schema_state(
        "005_github_repository_sync"
    )

    with pytest.raises(RuntimeError, match="exist before revision 006"):
        validate_revision_state(
            "005_github_repository_sync",
            tables,
            integration_columns,
            {"context_type"},
            set(),
        )


def test_preflight_rejects_incomplete_revision_006_schema():
    tables, integration_columns, conversation_columns, _ = valid_schema_state(
        "006_engineering_assistant_context"
    )

    with pytest.raises(RuntimeError, match="schema is incomplete"):
        validate_revision_state(
            "006_engineering_assistant_context",
            tables,
            integration_columns,
            conversation_columns - {"repository_id"},
            {"metadata"},
        )


def test_preflight_rejects_integration_column_before_revision_004():
    tables, _, conversation_columns, chat_message_columns = valid_schema_state(
        "003_personal_organizations"
    )

    with pytest.raises(RuntimeError, match="external_account_type"):
        validate_revision_state(
            "003_personal_organizations",
            tables,
            {"external_account_type"},
            conversation_columns,
            chat_message_columns,
        )
