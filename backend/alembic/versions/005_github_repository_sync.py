"""Add GitHub repository synchronization tables.

Revision ID: 005_github_repository_sync
Revises: 004_github_integration
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "005_github_repository_sync"
down_revision = "004_github_integration"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "github_repository_sync_states",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("integration_connection_id", sa.Integer(), nullable=False),
        sa.Column("github_repository_id", sa.BigInteger(), nullable=False),
        sa.Column("repository_full_name", sa.String(length=255), nullable=False),
        sa.Column("owner", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=True),
        sa.Column("last_successful_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempted_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("issues_cursor", sa.String(length=64), nullable=True),
        sa.Column("pulls_cursor", sa.String(length=64), nullable=True),
        sa.Column("commits_cursor", sa.String(length=64), nullable=True),
        sa.Column("sync_status", sa.String(length=50), nullable=False, server_default=sa.text("'idle'")),
        sa.Column("last_error_summary", sa.Text(), nullable=True),
        sa.Column("issue_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("pull_request_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("commit_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("review_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["integration_connection_id"], ["integration_connections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("integration_connection_id", "github_repository_id", name="uq_github_sync_state_conn_repo"),
    )
    op.create_index("ix_github_repository_sync_states_integration_connection_id", "github_repository_sync_states", ["integration_connection_id"])
    op.create_index("ix_github_repository_sync_states_github_repository_id", "github_repository_sync_states", ["github_repository_id"])
    op.create_index("ix_github_repository_sync_states_sync_status", "github_repository_sync_states", ["sync_status"])

    op.create_table(
        "github_sync_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_state_id", sa.Integer(), nullable=False),
        sa.Column("integration_repository_id", sa.Integer(), nullable=True),
        sa.Column("triggered_by", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("imported_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("issues_synced", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("pull_requests_synced", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("commits_synced", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reviews_synced", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_incremental", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("capped", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["sync_state_id"], ["github_repository_sync_states.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["integration_repository_id"], ["integration_repositories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["triggered_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_github_sync_runs_sync_state_id", "github_sync_runs", ["sync_state_id"])
    op.create_index("ix_github_sync_runs_integration_repository_id", "github_sync_runs", ["integration_repository_id"])
    op.create_index("ix_github_sync_runs_triggered_by", "github_sync_runs", ["triggered_by"])
    op.create_index("ix_github_sync_runs_status", "github_sync_runs", ["status"])

    op.create_table(
        "github_issues",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_state_id", sa.Integer(), nullable=False),
        sa.Column("github_issue_id", sa.BigInteger(), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("labels", _json_type(), nullable=False),
        sa.Column("assignees", _json_type(), nullable=False),
        sa.Column("author_login", sa.String(length=255), nullable=True),
        sa.Column("github_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("github_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("github_closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["sync_state_id"], ["github_repository_sync_states.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_state_id", "github_issue_id", name="uq_github_issues_repo_issue_id"),
    )
    op.create_index("ix_github_issues_sync_state_id", "github_issues", ["sync_state_id"])
    op.create_index("ix_github_issues_github_issue_id", "github_issues", ["github_issue_id"])
    op.create_index("ix_github_issues_issue_number", "github_issues", ["issue_number"])
    op.create_index("ix_github_issues_state", "github_issues", ["state"])
    op.create_index("ix_github_issues_github_updated_at", "github_issues", ["github_updated_at"])

    op.create_table(
        "github_pull_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_state_id", sa.Integer(), nullable=False),
        sa.Column("github_pr_id", sa.BigInteger(), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("draft", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("author_login", sa.String(length=255), nullable=True),
        sa.Column("assignees", _json_type(), nullable=False),
        sa.Column("requested_reviewers", _json_type(), nullable=False),
        sa.Column("base_branch", sa.String(length=255), nullable=True),
        sa.Column("head_branch", sa.String(length=255), nullable=True),
        sa.Column("merged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("github_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("github_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("github_closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("github_merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["sync_state_id"], ["github_repository_sync_states.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_state_id", "github_pr_id", name="uq_github_prs_repo_pr_id"),
    )
    op.create_index("ix_github_pull_requests_sync_state_id", "github_pull_requests", ["sync_state_id"])
    op.create_index("ix_github_pull_requests_github_pr_id", "github_pull_requests", ["github_pr_id"])
    op.create_index("ix_github_pull_requests_pr_number", "github_pull_requests", ["pr_number"])
    op.create_index("ix_github_pull_requests_state", "github_pull_requests", ["state"])
    op.create_index("ix_github_pull_requests_github_updated_at", "github_pull_requests", ["github_updated_at"])

    op.create_table(
        "github_commits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_state_id", sa.Integer(), nullable=False),
        sa.Column("sha", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("author_name", sa.String(length=255), nullable=True),
        sa.Column("author_email", sa.String(length=255), nullable=True),
        sa.Column("committer_name", sa.String(length=255), nullable=True),
        sa.Column("committer_email", sa.String(length=255), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=False),
        sa.Column("branch", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["sync_state_id"], ["github_repository_sync_states.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_state_id", "sha", name="uq_github_commits_repo_sha"),
    )
    op.create_index("ix_github_commits_sync_state_id", "github_commits", ["sync_state_id"])
    op.create_index("ix_github_commits_sha", "github_commits", ["sha"])
    op.create_index("ix_github_commits_committed_at", "github_commits", ["committed_at"])

    op.create_table(
        "github_pull_request_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_state_id", sa.Integer(), nullable=False),
        sa.Column("pull_request_id", sa.Integer(), nullable=False),
        sa.Column("github_review_id", sa.BigInteger(), nullable=False),
        sa.Column("reviewer_login", sa.String(length=255), nullable=True),
        sa.Column("state", sa.String(length=64), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["sync_state_id"], ["github_repository_sync_states.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pull_request_id"], ["github_pull_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_state_id", "github_review_id", name="uq_github_pr_reviews_repo_review_id"),
    )
    op.create_index("ix_github_pull_request_reviews_sync_state_id", "github_pull_request_reviews", ["sync_state_id"])
    op.create_index("ix_github_pull_request_reviews_pull_request_id", "github_pull_request_reviews", ["pull_request_id"])
    op.create_index("ix_github_pull_request_reviews_github_review_id", "github_pull_request_reviews", ["github_review_id"])
    op.create_index("ix_github_pull_request_reviews_submitted_at", "github_pull_request_reviews", ["submitted_at"])


def downgrade() -> None:
    op.drop_table("github_pull_request_reviews")
    op.drop_table("github_commits")
    op.drop_table("github_pull_requests")
    op.drop_table("github_issues")
    op.drop_table("github_sync_runs")
    op.drop_table("github_repository_sync_states")

