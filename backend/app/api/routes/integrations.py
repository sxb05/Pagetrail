from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.db.models import (
    GitHubCommit,
    GitHubIssue,
    GitHubPullRequest,
    GitHubPullRequestReview,
    GitHubRepositorySyncState,
    GitHubSyncRun,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationRepository,
)
from app.schemas.integrations import (
    GitHubCallbackRequest,
    GitHubCallbackResponse,
    GitHubCommitResponse,
    GitHubConnectionResponse,
    GitHubInstallStartRequest,
    GitHubInstallStartResponse,
    GitHubIssueResponse,
    GitHubPullRequestResponse,
    GitHubPullRequestReviewResponse,
    GitHubRepositoryItem,
    GitHubSyncStatusResponse,
    GitHubSyncTriggerResponse,
    IntegrationRepositoryLinkRequest,
    IntegrationRepositoryResponse,
    IntegrationRepositoryWithSyncResponse,
)
from app.services.github_sync import synchronize_repository
from app.services.github_integration import (
    GitHubAPIError,
    GitHubConfigurationError,
    consume_install_state,
    create_install_state,
    extract_installation_id,
    get_github_connection_for_org,
    link_repository_to_project,
    list_installation_repositories,
    record_audit_log,
    upsert_github_connection,
    verify_github_installation,
)
from app.services.project_operations import (
    ensure_personal_organization,
    get_project,
    require_org_member,
    require_project_manager,
    require_project_member,
)


router = APIRouter(tags=["github integrations"])


@router.post(
    "/api/integrations/github/install",
    response_model=GitHubInstallStartResponse,
)
def start_github_installation(
    payload: GitHubInstallStartRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    try:
        install_url, state = create_install_state(
            db,
            organization_id=payload.organization_id,
            user=current_user,
            project_id=payload.project_id,
        )
    except GitHubConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None

    db.commit()
    return GitHubInstallStartResponse(install_url=install_url, state=state)


@router.post(
    "/api/integrations/github/callback",
    response_model=GitHubCallbackResponse,
)
def complete_github_installation(
    payload: GitHubCallbackRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    state_row = consume_install_state(db, state=payload.state, user=current_user)

    if payload.setup_action == "cancel" or payload.installation_id is None:
        db.commit()
        return GitHubCallbackResponse(
            status="cancelled",
            detail="GitHub App installation was cancelled or did not complete.",
            organization_id=state_row.organization_id,
            project_id=state_row.project_id,
            connection=None,
        )

    try:
        installation_data = verify_github_installation(payload.installation_id)
    except GitHubConfigurationError as exc:
        db.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except GitHubAPIError as exc:
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc)) from None

    connection = upsert_github_connection(
        db,
        organization_id=state_row.organization_id,
        user=current_user,
        installation_data=installation_data,
    )
    db.commit()
    db.refresh(connection)
    return GitHubCallbackResponse(
        status="connected",
        detail="GitHub App installation connected.",
        organization_id=state_row.organization_id,
        project_id=state_row.project_id,
        connection=connection,
    )


@router.get(
    "/api/organizations/{organization_id}/integrations/github",
    response_model=list[GitHubConnectionResponse],
)
def list_organization_github_connections(
    organization_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    require_org_member(db, organization_id, current_user)
    return (
        db.query(IntegrationConnection)
        .filter_by(
            organization_id=organization_id,
            provider=IntegrationProvider.GITHUB.value,
            connection_status="active",
        )
        .order_by(IntegrationConnection.id.desc())
        .all()
    )


@router.get(
    "/api/integrations/{connection_id}/repositories",
    response_model=list[GitHubRepositoryItem],
)
def list_connection_repositories(
    connection_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, max_length=255),
):
    connection = get_github_connection_for_org(db, connection_id, current_user)
    if connection.connection_status != "active":
        raise HTTPException(status_code=409, detail="GitHub integration is disconnected.")

    installation_id = extract_installation_id(connection)
    try:
        return list_installation_repositories(installation_id, query=q)
    except GitHubConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.post(
    "/api/projects/{project_id}/integrations/github/repositories",
    response_model=IntegrationRepositoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def associate_project_repository(
    project_id: int,
    payload: IntegrationRepositoryLinkRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    project = get_project(db, project_id, current_user)
    require_project_manager(db, project_id, current_user)
    connection = get_github_connection_for_org(
        db,
        payload.integration_connection_id,
        current_user,
    )
    try:
        repo_record = link_repository_to_project(
            db,
            project=project,
            connection=connection,
            github_repository_id=payload.github_repository_id,
            user=current_user,
        )
    except GitHubConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    db.commit()
    db.refresh(repo_record)
    return repo_record


def _get_authorized_project_repo(
    db: Session,
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    *,
    require_manager: bool = False,
):
    project = get_project(db, project_id, current_user)
    if require_manager:
        require_project_manager(db, project_id, current_user)
    else:
        require_project_member(db, project_id, current_user)

    repo_record = db.get(IntegrationRepository, repository_id)
    if repo_record is None or repo_record.project_id != project_id or not repo_record.is_active:
        raise HTTPException(status_code=404, detail="Repository association not found.")

    connection = db.get(IntegrationConnection, repo_record.integration_connection_id)
    if (
        connection is None
        or connection.provider != IntegrationProvider.GITHUB.value
        or connection.organization_id != project.organization_id
    ):
        raise HTTPException(status_code=404, detail="GitHub integration not found.")
    return project, repo_record


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories",
    response_model=list[IntegrationRepositoryWithSyncResponse],
)
def list_project_repositories(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    get_project(db, project_id, current_user)
    require_project_member(db, project_id, current_user)
    repos = (
        db.query(IntegrationRepository)
        .filter_by(project_id=project_id, is_active=True)
        .order_by(IntegrationRepository.id.desc())
        .all()
    )
    if not repos:
        return []

    conn_ids = {repo.integration_connection_id for repo in repos}
    gh_ids = {repo.github_repository_id for repo in repos}
    states = (
        db.query(GitHubRepositorySyncState)
        .filter(
            GitHubRepositorySyncState.integration_connection_id.in_(conn_ids),
            GitHubRepositorySyncState.github_repository_id.in_(gh_ids),
        )
        .all()
    )
    state_by_key = {
        (s.integration_connection_id, s.github_repository_id): s for s in states
    }

    results: list[IntegrationRepositoryWithSyncResponse] = []
    for repo in repos:
        sync_state = state_by_key.get((repo.integration_connection_id, repo.github_repository_id))
        item = IntegrationRepositoryWithSyncResponse.model_validate(repo)
        if sync_state is not None:
            item.sync_status = sync_state.sync_status
            item.last_successful_sync_at = sync_state.last_successful_sync_at
            item.last_attempted_sync_at = sync_state.last_attempted_sync_at
            item.last_error_summary = sync_state.last_error_summary
            item.issue_count = sync_state.issue_count
            item.pull_request_count = sync_state.pull_request_count
            item.commit_count = sync_state.commit_count
            item.review_count = sync_state.review_count
        results.append(item)
    return results


@router.post(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/sync",
    response_model=GitHubSyncTriggerResponse,
)
def sync_project_repository(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user, require_manager=True
    )
    run, sync_state = synchronize_repository(
        db, project=project, repo=repo_record, user=current_user
    )
    return GitHubSyncTriggerResponse(
        repository_id=repo_record.id,
        repository_full_name=repo_record.repository_full_name,
        run=run,
        sync_state=sync_state,
    )


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/sync-status",
    response_model=GitHubSyncStatusResponse,
)
def get_project_repository_sync_status(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=10, ge=1, le=50),
):
    _project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user
    )
    sync_state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo_record.integration_connection_id,
            github_repository_id=repo_record.github_repository_id,
        )
        .first()
    )
    runs = []
    if sync_state is not None:
        runs = (
            db.query(GitHubSyncRun)
            .filter_by(sync_state_id=sync_state.id)
            .order_by(GitHubSyncRun.id.desc())
            .limit(limit)
            .all()
        )
    return GitHubSyncStatusResponse(
        repository_id=repo_record.id,
        repository_full_name=repo_record.repository_full_name,
        sync_state=sync_state,
        recent_runs=runs,
    )


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/issues",
    response_model=list[GitHubIssueResponse],
)
def list_synced_repository_issues(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    state: str | None = Query(default=None, max_length=32),
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    _project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user
    )
    sync_state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo_record.integration_connection_id,
            github_repository_id=repo_record.github_repository_id,
        )
        .first()
    )
    if sync_state is None:
        return []
    query = db.query(GitHubIssue).filter_by(sync_state_id=sync_state.id, is_deleted=False)
    if state:
        query = query.filter(GitHubIssue.state == state)
    if q:
        query = query.filter(GitHubIssue.title.ilike(f"%{q.strip()}%"))
    return (
        query.order_by(GitHubIssue.github_updated_at.desc(), GitHubIssue.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/pull-requests",
    response_model=list[GitHubPullRequestResponse],
)
def list_synced_repository_pull_requests(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    state: str | None = Query(default=None, max_length=32),
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    _project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user
    )
    sync_state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo_record.integration_connection_id,
            github_repository_id=repo_record.github_repository_id,
        )
        .first()
    )
    if sync_state is None:
        return []
    query = db.query(GitHubPullRequest).filter_by(sync_state_id=sync_state.id)
    if state:
        query = query.filter(GitHubPullRequest.state == state)
    if q:
        query = query.filter(GitHubPullRequest.title.ilike(f"%{q.strip()}%"))
    return (
        query.order_by(GitHubPullRequest.github_updated_at.desc(), GitHubPullRequest.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/commits",
    response_model=list[GitHubCommitResponse],
)
def list_synced_repository_commits(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    _project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user
    )
    sync_state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo_record.integration_connection_id,
            github_repository_id=repo_record.github_repository_id,
        )
        .first()
    )
    if sync_state is None:
        return []
    query = db.query(GitHubCommit).filter_by(sync_state_id=sync_state.id)
    if q:
        query = query.filter(GitHubCommit.message.ilike(f"%{q.strip()}%"))
    return (
        query.order_by(GitHubCommit.committed_at.desc(), GitHubCommit.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/pull-requests/{pull_number}/reviews",
    response_model=list[GitHubPullRequestReviewResponse],
)
def list_synced_pr_reviews(
    project_id: int,
    repository_id: int,
    pull_number: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    _project, repo_record = _get_authorized_project_repo(
        db, project_id, repository_id, current_user
    )
    sync_state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo_record.integration_connection_id,
            github_repository_id=repo_record.github_repository_id,
        )
        .first()
    )
    if sync_state is None:
        return []
    pr = (
        db.query(GitHubPullRequest)
        .filter_by(sync_state_id=sync_state.id, pr_number=pull_number)
        .first()
    )
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull request not found.")
    return (
        db.query(GitHubPullRequestReview)
        .filter_by(sync_state_id=sync_state.id, pull_request_id=pr.id)
        .order_by(GitHubPullRequestReview.submitted_at.desc(), GitHubPullRequestReview.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.delete(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_project_repository(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    project = get_project(db, project_id, current_user)
    require_project_manager(db, project_id, current_user)
    repo_record = db.get(IntegrationRepository, repository_id)
    if repo_record is None or repo_record.project_id != project_id:
        raise HTTPException(status_code=404, detail="Repository association not found.")

    before_state = {
        "github_repository_id": repo_record.github_repository_id,
        "repository_full_name": repo_record.repository_full_name,
    }
    db.delete(repo_record)
    record_audit_log(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=current_user.id,
        action="integration.github.repository_unlinked",
        resource_type="integration_repository",
        resource_id=str(repository_id),
        before_state=before_state,
    )
    db.commit()


@router.delete(
    "/api/integrations/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def disconnect_github_integration(
    connection_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    connection = get_github_connection_for_org(
        db,
        connection_id,
        current_user,
        require_manager=True,
    )
    before_state = {
        "external_account_id": connection.external_account_id,
        "display_name": connection.display_name,
        "connection_status": connection.connection_status,
    }
    record_audit_log(
        db,
        organization_id=connection.organization_id,
        actor_id=current_user.id,
        action="integration.github.disconnected",
        resource_type="integration_connection",
        resource_id=str(connection.id),
        before_state=before_state,
    )
    db.delete(connection)
    db.commit()




@router.post(
    "/api/projects/{project_id}/integrations/github/repositories/{repository_id}/index",
)
async def index_project_repository_code(
    project_id: int,
    repository_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.engineering_context import authorize_project_repository
    from app.services.rag import index_repository_snapshot_to_rag
    from app.services.repository_tools import fetch_repository_snapshot
    from app.services.scan_deadline import ScanDeadline

    require_project_manager(db, project_id, current_user)
    authorized = authorize_project_repository(
        db,
        project_id=project_id,
        repository_id=repository_id,
        user=current_user,
    )
    deadline = ScanDeadline.start(25.0)
    snapshot = await fetch_repository_snapshot(
        repository_id=authorized.repository.id,
        owner=authorized.repository.owner,
        name=authorized.repository.name,
        installation_id=authorized.installation_id,
        default_branch=authorized.repository.default_branch,
        deadline=deadline,
    )
    return index_repository_snapshot_to_rag(
        project_id=project_id,
        repository_id=authorized.repository.id,
        commit_sha=snapshot.commit_sha,
        files=snapshot.files,
        user_id=current_user.id,
    )


class WorkspaceOAuthStartRequest(BaseModel):
    project_id: int | None = None


class WorkspaceOAuthCallbackRequest(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=1, max_length=512)


class WorkspaceScopeUpdateRequest(BaseModel):
    selected_calendars: list[str] | None = None
    selected_channels: list[str] | None = None
    mail_query_filters: list[str] | None = None
    project_ids: list[int] | None = None


class WorkspaceSyncRequest(BaseModel):
    project_id: int
    query: str | None = Field(default=None, max_length=256)
    max_results: int = Field(default=20, ge=1, le=50)


@router.get("/api/integrations/providers")
def list_workspace_providers(
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.external_integrations import list_external_integration_providers
    from app.services.workspace_integrations import MicrosoftGraphFoundation, PROVIDERS, _conn_meta

    org = ensure_personal_organization(db, current_user)
    items = list_external_integration_providers(db, current_user)
    conns = {
        c.provider: c
        for c in db.query(IntegrationConnection)
        .filter(IntegrationConnection.organization_id == org.id)
        .all()
    }
    for item in items:
        prov = item["provider"]
        conn = conns.get(prov)
        adapter = PROVIDERS.get(prov)
        if adapter is not None:
            item["implemented_sync"] = True
            item["credentials_configured"] = adapter.is_configured()
            item["missing_env"] = adapter.missing_env()
        if conn is not None:
            meta = _conn_meta(conn)
            item["selected_calendars"] = meta.get("selected_calendars", [])
            item["selected_channels"] = meta.get("selected_channels", [])
            item["mail_query_filters"] = meta.get("mail_query_filters", [])
            item["project_ids"] = meta.get("project_ids", [])
            item["last_sync_at"] = meta.get("last_sync_at")
            item["last_error"] = meta.get("last_error")
            item["status_detail"] = meta.get("status_detail") or conn.connection_status
        else:
            item["selected_calendars"] = []
            item["selected_channels"] = []
            item["mail_query_filters"] = []
            item["project_ids"] = []
            item["last_sync_at"] = None
            item["last_error"] = None
            item["status_detail"] = "not_configured" if not item["credentials_configured"] else "not_connected"
        if prov in {"outlook", "teams"}:
            ms = MicrosoftGraphFoundation.status_summary()
            item["credentials_configured"] = ms["configured"]
            item["missing_env"] = ms["missing_env"]
            item["status_detail"] = ms["status"]
    return {"providers": items}


@router.post("/api/integrations/{provider}/oauth/start")
def start_workspace_oauth(
    provider: str,
    payload: WorkspaceOAuthStartRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.workspace_integrations import PROVIDERS

    adapter = PROVIDERS.get(provider)
    if adapter is None:
        raise HTTPException(status_code=404, detail=f"Unsupported OAuth provider: {provider}")
    try:
        return adapter.build_authorize_url(db, user=current_user, project_id=payload.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/api/integrations/{provider}/oauth/callback")
def complete_workspace_oauth(
    provider: str,
    payload: WorkspaceOAuthCallbackRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.workspace_integrations import PROVIDERS, _conn_meta

    adapter = PROVIDERS.get(provider)
    if adapter is None:
        raise HTTPException(status_code=404, detail=f"Unsupported OAuth provider: {provider}")
    try:
        conn = adapter.exchange_code(db, user=current_user, code=payload.code, state=payload.state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    meta = _conn_meta(conn)
    return {
        "provider": conn.provider,
        "connection_status": conn.connection_status,
        "display_name": conn.display_name,
        "scopes": meta.get("scopes", []),
        "project_ids": meta.get("project_ids", []),
    }


@router.patch("/api/integrations/{provider}/scope")
def update_workspace_integration_scope(
    provider: str,
    payload: WorkspaceScopeUpdateRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.workspace_integrations import _conn_meta

    org = ensure_personal_organization(db, current_user)
    conn = (
        db.query(IntegrationConnection)
        .filter(
            IntegrationConnection.organization_id == org.id,
            IntegrationConnection.provider == provider,
            IntegrationConnection.connection_status == "active",
        )
        .first()
    )
    if conn is None:
        raise HTTPException(status_code=404, detail="Active integration connection not found.")
    meta = _conn_meta(conn)
    if payload.selected_calendars is not None:
        meta["selected_calendars"] = [c.strip() for c in payload.selected_calendars if c.strip()][:10]
    if payload.selected_channels is not None:
        meta["selected_channels"] = [c.strip() for c in payload.selected_channels if c.strip()][:10]
    if payload.mail_query_filters is not None:
        meta["mail_query_filters"] = [q.strip() for q in payload.mail_query_filters if q.strip()][:5]
    if payload.project_ids is not None:
        for pid in payload.project_ids:
            get_project(db, pid, current_user)
        meta["project_ids"] = list(dict.fromkeys(payload.project_ids))
    conn.granted_scopes = meta
    db.commit()
    return {"provider": provider, "scope": meta}


@router.post("/api/integrations/{provider}/sync")
def sync_workspace_provider(
    provider: str,
    payload: WorkspaceSyncRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.workspace_integrations import (
        GmailProvider,
        GoogleCalendarProvider,
        PROVIDERS,
        SlackProvider,
    )

    adapter = PROVIDERS.get(provider)
    if adapter is None:
        raise HTTPException(status_code=404, detail=f"Sync is not implemented for provider: {provider}")
    org = ensure_personal_organization(db, current_user)
    conn = (
        db.query(IntegrationConnection)
        .filter(
            IntegrationConnection.organization_id == org.id,
            IntegrationConnection.provider == provider,
            IntegrationConnection.connection_status == "active",
        )
        .first()
    )
    if conn is None:
        raise HTTPException(status_code=404, detail=f"No active {provider} connection found.")
    try:
        if isinstance(adapter, GoogleCalendarProvider):
            return adapter.sync_project_events(
                db, conn=conn, project_id=payload.project_id, user=current_user, max_results=payload.max_results
            )
        if isinstance(adapter, GmailProvider):
            return adapter.sync_project_messages(
                db,
                conn=conn,
                project_id=payload.project_id,
                user=current_user,
                query=payload.query,
                max_results=payload.max_results,
            )
        if isinstance(adapter, SlackProvider):
            return adapter.sync_project_channels(
                db, conn=conn, project_id=payload.project_id, user=current_user, limit_per_channel=payload.max_results
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    raise HTTPException(status_code=400, detail=f"Unsupported sync provider: {provider}")


@router.delete("/api/integrations/providers/{provider}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_workspace_provider(
    provider: str,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    from app.services.workspace_integrations import PROVIDERS

    adapter = PROVIDERS.get(provider)
    if adapter is None:
        raise HTTPException(status_code=404, detail=f"Unsupported provider: {provider}")
    org = ensure_personal_organization(db, current_user)
    conn = (
        db.query(IntegrationConnection)
        .filter(
            IntegrationConnection.organization_id == org.id,
            IntegrationConnection.provider == provider,
        )
        .first()
    )
    if conn is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    adapter.disconnect(db, conn, current_user)


@router.get("/api/projects/{project_id}/timeline")
def get_project_timeline(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    provider: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=100),
):
    from app.services.workspace_integrations import get_unified_project_timeline

    return get_unified_project_timeline(
        db,
        project_id=project_id,
        user=current_user,
        provider=provider,
        event_type=event_type,
        actor=actor,
        limit=limit,
    )
