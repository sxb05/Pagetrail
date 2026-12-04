"""Add GitHub App integration repository and install state tables.

Revision ID: 004_github_integration
Revises: 003_personal_organizations
"""

from alembic import op
import sqlalchemy as sa


revision = "004_github_integration"
down_revision = "003_personal_organizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "integration_connections",
        sa.Column("external_account_type", sa.String(length=50), nullable=True),
    )

    op.create_table(
        "integration_repositories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("integration_connection_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("github_repository_id", sa.BigInteger(), nullable=False),
        sa.Column("repository_full_name", sa.String(length=255), nullable=False),
        sa.Column("owner", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["integration_connection_id"],
            ["integration_connections.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "github_repository_id",
            name="uq_integration_repositories_project_github_id",
        ),
    )
    op.create_index(
        "ix_integration_repositories_integration_connection_id",
        "integration_repositories",
        ["integration_connection_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_repositories_project_id",
        "integration_repositories",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_repositories_github_repository_id",
        "integration_repositories",
        ["github_repository_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_repositories_is_active",
        "integration_repositories",
        ["is_active"],
        unique=False,
    )

    op.create_table(
        "integration_install_states",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("state_token_hash", sa.String(length=128), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_integration_install_states_state_token_hash",
        "integration_install_states",
        ["state_token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_integration_install_states_organization_id",
        "integration_install_states",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_install_states_project_id",
        "integration_install_states",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_install_states_user_id",
        "integration_install_states",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_integration_install_states_expires_at",
        "integration_install_states",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_integration_install_states_expires_at",
        table_name="integration_install_states",
    )
    op.drop_index(
        "ix_integration_install_states_user_id",
        table_name="integration_install_states",
    )
    op.drop_index(
        "ix_integration_install_states_project_id",
        table_name="integration_install_states",
    )
    op.drop_index(
        "ix_integration_install_states_organization_id",
        table_name="integration_install_states",
    )
    op.drop_index(
        "ix_integration_install_states_state_token_hash",
        table_name="integration_install_states",
    )
    op.drop_table("integration_install_states")

    op.drop_index(
        "ix_integration_repositories_is_active",
        table_name="integration_repositories",
    )
    op.drop_index(
        "ix_integration_repositories_github_repository_id",
        table_name="integration_repositories",
    )
    op.drop_index(
        "ix_integration_repositories_project_id",
        table_name="integration_repositories",
    )
    op.drop_index(
        "ix_integration_repositories_integration_connection_id",
        table_name="integration_repositories",
    )
    op.drop_table("integration_repositories")

    op.drop_column("integration_connections", "external_account_type")

