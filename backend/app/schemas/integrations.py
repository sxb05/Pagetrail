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

