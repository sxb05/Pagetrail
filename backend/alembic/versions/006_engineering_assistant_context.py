"""Persist assistant context and structured message metadata.

Revision ID: 006_engineering_assistant_context
Revises: 005_github_repository_sync
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "006_engineering_assistant_context"
down_revision = "005_github_repository_sync"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "context_type",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'personal'"),
        ),
    )
    op.add_column("conversations", sa.Column("project_id", sa.Integer(), nullable=True))
    op.add_column("conversations", sa.Column("repository_id", sa.Integer(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("repository_full_name", sa.String(length=255), nullable=True),
    )
    op.create_foreign_key(
        "fk_conversations_project_id_projects",
        "conversations",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_conversations_repository_id_integration_repositories",
        "conversations",
        "integration_repositories",
        ["repository_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_conversations_project_id", "conversations", ["project_id"])
    op.create_index("ix_conversations_repository_id", "conversations", ["repository_id"])
    op.add_column(
        "chat_messages",
        sa.Column(
            "metadata",
            _json_type(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("chat_messages", "metadata")
    op.drop_index("ix_conversations_repository_id", table_name="conversations")
    op.drop_index("ix_conversations_project_id", table_name="conversations")
    op.drop_constraint(
        "fk_conversations_repository_id_integration_repositories",
        "conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_conversations_project_id_projects",
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "repository_full_name")
    op.drop_column("conversations", "repository_id")
    op.drop_column("conversations", "project_id")
    op.drop_column("conversations", "context_type")
