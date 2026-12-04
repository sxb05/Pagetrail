from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class GitHubInstallStartRequest(ORMModel):
    organization_id: int
    project_id: int | None = None


class GitHubInstallStartResponse(ORMModel):
    install_url: str
    state: str


class GitHubCallbackRequest(ORMModel):
    state: str = Field(min_length=1, max_length=512)
    installation_id: int | None = Field(default=None, gt=0)
    setup_action: str | None = Field(default=None, max_length=64)


class GitHubConnectionResponse(ORMModel):
    id: int
    organization_id: int
    provider: str
    external_account_id: str
    external_account_type: str | None
    display_name: str | None
    granted_scopes: dict | list
    connection_status: str
    created_at: datetime
    updated_at: datetime


class GitHubCallbackResponse(ORMModel):
    status: str
    detail: str
    organization_id: int
    project_id: int | None = None
    connection: GitHubConnectionResponse | None = None


class GitHubRepositoryItem(ORMModel):
    github_repository_id: int
    repository_full_name: str
    owner: str
    name: str
    default_branch: str | None = None
    private: bool = False


class IntegrationRepositoryLinkRequest(ORMModel):
    integration_connection_id: int
    github_repository_id: int = Field(gt=0)


class IntegrationRepositoryResponse(ORMModel):
    id: int
    integration_connection_id: int
    project_id: int
    github_repository_id: int
    repository_full_name: str
    owner: str
    name: str
    default_branch: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime




class GitHubSyncRunResponse(ORMModel):
    id: int
    sync_state_id: int
    integration_repository_id: int | None
    triggered_by: int | None
    started_at: datetime
    completed_at: datetime | None
    status: str
    imported_count: int
    updated_count: int
    issues_synced: int
    pull_requests_synced: int
    commits_synced: int
    reviews_synced: int
    is_incremental: bool
    capped: bool
    error_summary: str | None


class GitHubRepositorySyncStateResponse(ORMModel):
    id: int
    integration_connection_id: int
    github_repository_id: int
    repository_full_name: str
    owner: str
    name: str
    default_branch: str | None
    last_successful_sync_at: datetime | None
    last_attempted_sync_at: datetime | None
    sync_status: str
    last_error_summary: str | None
    issue_count: int
    pull_request_count: int
    commit_count: int
    review_count: int


class GitHubSyncStatusResponse(ORMModel):
    repository_id: int
    repository_full_name: str
    sync_state: GitHubRepositorySyncStateResponse | None = None
    recent_runs: list[GitHubSyncRunResponse] = []


class GitHubSyncTriggerResponse(ORMModel):
    repository_id: int
    repository_full_name: str
    run: GitHubSyncRunResponse
    sync_state: GitHubRepositorySyncStateResponse


class IntegrationRepositoryWithSyncResponse(IntegrationRepositoryResponse):
    sync_status: str = "idle"
    last_successful_sync_at: datetime | None = None
    last_attempted_sync_at: datetime | None = None
    last_error_summary: str | None = None
    issue_count: int = 0
    pull_request_count: int = 0
    commit_count: int = 0
    review_count: int = 0


class GitHubIssueResponse(ORMModel):
    id: int
    github_issue_id: int
    issue_number: int
    title: str
    body: str | None
    state: str
    labels: list[str]
    assignees: list[str]
    author_login: str | None
    github_created_at: datetime | None
    github_updated_at: datetime | None
    github_closed_at: datetime | None
    html_url: str


class GitHubPullRequestResponse(ORMModel):
    id: int
    github_pr_id: int
    pr_number: int
    title: str
    body: str | None
    state: str
    draft: bool
    author_login: str | None
    assignees: list[str]
    requested_reviewers: list[str]
    base_branch: str | None
    head_branch: str | None
    merged: bool
    github_created_at: datetime | None
    github_updated_at: datetime | None
    github_closed_at: datetime | None
    github_merged_at: datetime | None
    html_url: str


class GitHubCommitResponse(ORMModel):
    id: int
    sha: str
    message: str
    author_name: str | None
    author_email: str | None
    committer_name: str | None
    committer_email: str | None
    committed_at: datetime | None
    html_url: str
    branch: str | None


class GitHubPullRequestReviewResponse(ORMModel):
    id: int
    github_review_id: int
    reviewer_login: str | None
    state: str
    body: str | None
    submitted_at: datetime | None
    commit_sha: str | None
    html_url: str | None
