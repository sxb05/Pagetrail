from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.db.models import IntegrationConnection, IntegrationProvider, IntegrationRepository
from app.schemas.integrations import (
    GitHubCallbackRequest,
    GitHubCallbackResponse,
    GitHubConnectionResponse,
    GitHubInstallStartRequest,
    GitHubInstallStartResponse,
    GitHubRepositoryItem,
    IntegrationRepositoryLinkRequest,
    IntegrationRepositoryResponse,
)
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


@router.get(
    "/api/projects/{project_id}/integrations/github/repositories",
    response_model=list[IntegrationRepositoryResponse],
)
def list_project_repositories(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    get_project(db, project_id, current_user)
    require_project_member(db, project_id, current_user)
    return (
        db.query(IntegrationRepository)
        .filter_by(project_id=project_id, is_active=True)
        .order_by(IntegrationRepository.id.desc())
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

