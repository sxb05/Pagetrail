"""Add scoped RAG ownership and source attribution columns.

Revision ID: 007_rag_scope
Revises: 006_assistant_context
"""

from alembic import op
import sqlalchemy as sa


revision = "007_rag_scope"
down_revision = "006_assistant_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "rag_documents",
        "thread_id",
        existing_type=sa.String(length=255),
        nullable=True,
    )
    op.add_column("rag_documents", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("rag_documents", sa.Column("project_id", sa.Integer(), nullable=True))
    op.add_column("rag_documents", sa.Column("repository_id", sa.Integer(), nullable=True))
    op.add_column(
        "rag_documents",
        sa.Column(
            "source_type",
            sa.String(length=50),
            nullable=False,
            server_default=sa.text("'conversation_attachment'"),
        ),
    )
    op.add_column("rag_documents", sa.Column("source_id", sa.String(length=255), nullable=True))
    op.add_column("rag_documents", sa.Column("commit_sha", sa.String(length=64), nullable=True))

    op.create_foreign_key(
        "fk_rag_documents_user_id_users",
        "rag_documents",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_rag_documents_project_id_projects",
        "rag_documents",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_rag_documents_repository_id_integration_repositories",
        "rag_documents",
        "integration_repositories",
        ["repository_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.create_index("ix_rag_documents_user_id", "rag_documents", ["user_id"])
    op.create_index("ix_rag_documents_project_id", "rag_documents", ["project_id"])
    op.create_index("ix_rag_documents_repository_id", "rag_documents", ["repository_id"])
    op.create_index("ix_rag_documents_source_type", "rag_documents", ["source_type"])
    op.create_index("ix_rag_documents_commit_sha", "rag_documents", ["commit_sha"])

    op.execute(
        sa.text(
            """
            UPDATE rag_documents
            SET user_id = conversations.user_id
            FROM conversations
            WHERE rag_documents.thread_id = conversations.thread_id
              AND rag_documents.user_id IS NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_rag_documents_commit_sha", table_name="rag_documents")
    op.drop_index("ix_rag_documents_source_type", table_name="rag_documents")
    op.drop_index("ix_rag_documents_repository_id", table_name="rag_documents")
    op.drop_index("ix_rag_documents_project_id", table_name="rag_documents")
    op.drop_index("ix_rag_documents_user_id", table_name="rag_documents")

    op.drop_constraint(
        "fk_rag_documents_repository_id_integration_repositories",
        "rag_documents",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_rag_documents_project_id_projects",
        "rag_documents",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_rag_documents_user_id_users",
        "rag_documents",
        type_="foreignkey",
    )

    op.drop_column("rag_documents", "commit_sha")
    op.drop_column("rag_documents", "source_id")
    op.drop_column("rag_documents", "source_type")
    op.drop_column("rag_documents", "repository_id")
    op.drop_column("rag_documents", "project_id")
    op.drop_column("rag_documents", "user_id")
    op.alter_column(
        "rag_documents",
        "thread_id",
        existing_type=sa.String(length=255),
        nullable=False,
    )

