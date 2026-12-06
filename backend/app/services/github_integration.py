import asyncio
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    AuditLog,
    IntegrationConnection,
    IntegrationInstallState,
    IntegrationProvider,
    IntegrationRepository,
    Project,
    User,
)
from app.services.project_operations import (
    get_project,
    require_org_manager,
    require_org_member,
    require_project_manager,
)


logger = logging.getLogger(__name__)

_CREDENTIAL_PREFIX = "github_app:installation:"
_STATE_TTL_MINUTES = 15
_GITHUB_API_TIMEOUT = 10.0


class GitHubIntegrationError(RuntimeError):
    """Base error for GitHub App integration failures."""


class GitHubConfigurationError(GitHubIntegrationError):
    """Raised when server-side GitHub App credentials are missing or invalid."""


class GitHubAPIError(GitHubIntegrationError):
    """Raised when GitHub API returns an error or cannot be reached."""


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Pagetrail-GitHub-Integration",
    }


def _require_github_app_credentials() -> tuple[str, str, str]:
    app_id = (settings.GITHUB_APP_ID or "").strip()
    app_slug = (settings.GITHUB_APP_SLUG or "").strip()
    raw_key = (settings.GITHUB_APP_PRIVATE_KEY or "").strip()
    if not app_id or not app_slug or not raw_key:
        raise GitHubConfigurationError(
            "GitHub App integration is not configured on the server."
        )
    private_key = raw_key.replace("\\n", "\n")
    return app_id, app_slug, private_key


def build_github_app_jwt() -> str:
    """Create a short-lived RS256 JWT for GitHub App authentication."""
    app_id, _app_slug, private_key = _require_github_app_credentials()
    now = int(_utc_now().timestamp())
    payload = {
        "iat": now - 60,
        "exp": now + 540,
        "iss": app_id,
    }
    try:
        return jwt.encode(payload, private_key, algorithm="RS256")
    except Exception as exc:
        raise GitHubConfigurationError(
            "GitHub App private key configuration is invalid."
        ) from exc


def build_install_url(state: str) -> str:
    _app_id, app_slug, _private_key = _require_github_app_credentials()
    query = urlencode({"state": state})
    return f"https://github.com/apps/{app_slug}/installations/new?{query}"


def extract_installation_id(connection: IntegrationConnection) -> int:
    ref = connection.credential_reference or ""
    if not ref.startswith(_CREDENTIAL_PREFIX):
        raise HTTPException(
            status_code=502,
            detail="Stored GitHub connection reference is invalid.",
        )
    raw_id = ref[len(_CREDENTIAL_PREFIX):]
    if not raw_id.isdigit():
        raise HTTPException(
            status_code=502,
            detail="Stored GitHub connection reference is invalid.",
        )
    return int(raw_id)


def record_audit_log(
    db: Session,
    *,
    organization_id: int,
    actor_id: int,
    action: str,
    resource_type: str,
    resource_id: str,
    project_id: int | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            organization_id=organization_id,
            project_id=project_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            before_state=before_state,
            after_state=after_state,
        )
    )


def create_install_state(
    db: Session,
    *,
    organization_id: int,
    user: User,
    project_id: int | None = None,
) -> tuple[str, str]:
    require_org_manager(db, organization_id, user)
    if project_id is not None:
        project = get_project(db, project_id, user)
        if project.organization_id != organization_id:
            raise HTTPException(
                status_code=404,
                detail="Resource not found.",
            )
        require_project_manager(db, project_id, user)

    # Validate server config before issuing an installation URL.
    raw_state = secrets.token_urlsafe(32)
    install_url = build_install_url(raw_state)

    db.add(
        IntegrationInstallState(
            state_token_hash=_hash_state(raw_state),
            organization_id=organization_id,
            project_id=project_id,
            user_id=user.id,
            provider=IntegrationProvider.GITHUB.value,
            expires_at=_utc_now() + timedelta(minutes=_STATE_TTL_MINUTES),
        )
    )
    db.flush()
    return install_url, raw_state


def consume_install_state(
    db: Session,
    *,
    state: str,
    user: User,
) -> IntegrationInstallState:
    state_row = (
        db.query(IntegrationInstallState)
        .filter_by(
            state_token_hash=_hash_state(state),
            provider=IntegrationProvider.GITHUB.value,
        )
        .first()
    )
    if state_row is None:
        raise HTTPException(status_code=400, detail="Invalid GitHub installation state.")
    if state_row.used_at is not None:
        raise HTTPException(status_code=400, detail="GitHub installation state has already been used.")
    if _as_utc(state_row.expires_at) < _utc_now():
        raise HTTPException(status_code=400, detail="GitHub installation state has expired.")
    if state_row.user_id != user.id:
        raise HTTPException(status_code=403, detail="Permission denied.")

    require_org_manager(db, state_row.organization_id, user)
    state_row.used_at = _utc_now()
    db.flush()
    return state_row


def verify_github_installation(installation_id: int) -> dict[str, Any]:
    app_jwt = build_github_app_jwt()
    base_url = settings.GITHUB_API_BASE_URL.rstrip("/")
    try:
        with httpx.Client(timeout=_GITHUB_API_TIMEOUT) as client:
            response = client.get(
                f"{base_url}/app/installations/{installation_id}",
                headers=_github_headers(app_jwt),
            )
    except httpx.HTTPError as exc:
        logger.warning("GitHub installation verification request failed: %s", type(exc).__name__)
        raise GitHubAPIError("Unable to reach GitHub to verify installation.") from exc

    if response.status_code == 404:
        raise GitHubAPIError("GitHub installation was not found.")
    if response.status_code >= 400:
        logger.warning("GitHub installation verification returned HTTP %s", response.status_code)
        raise GitHubAPIError("GitHub rejected the installation verification request.")
    return response.json()


def create_installation_access_token(installation_id: int) -> str:
    """Exchange App JWT for a short-lived installation access token (in memory only)."""
    app_jwt = build_github_app_jwt()
    base_url = settings.GITHUB_API_BASE_URL.rstrip("/")
    try:
        with httpx.Client(timeout=_GITHUB_API_TIMEOUT) as client:
            response = client.post(
                f"{base_url}/app/installations/{installation_id}/access_tokens",
                headers=_github_headers(app_jwt),
            )
    except httpx.HTTPError as exc:
        logger.warning("GitHub installation token request failed: %s", type(exc).__name__)
        raise GitHubAPIError("Unable to obtain GitHub installation access token.") from exc

    if response.status_code >= 400:
        logger.warning("GitHub installation token request returned HTTP %s", response.status_code)
        raise GitHubAPIError("GitHub denied installation token generation.")

    data = response.json()
    token = data.get("token")
    if not token or not isinstance(token, str):
        raise GitHubAPIError("GitHub did not return a valid installation token.")
    return token


async def create_installation_access_token_async(
    installation_id: int,
    *,
    timeout_seconds: float,
) -> str:
    """Exchange an App JWT for a short-lived token without blocking scan cancellation."""
    app_jwt = build_github_app_jwt()
    base_url = settings.GITHUB_API_BASE_URL.rstrip("/")
    timeout = min(_GITHUB_API_TIMEOUT, timeout_seconds)
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{base_url}/app/installations/{installation_id}/access_tokens",
                    headers=_github_headers(app_jwt),
                )
    except TimeoutError:
        raise
    except httpx.TimeoutException as exc:
        logger.warning(
            "GitHub installation token request failed: %s",
            type(exc).__name__,
        )
        raise GitHubAPIError("GitHub installation token request timed out.") from exc
    except httpx.HTTPError as exc:
        logger.warning(
            "GitHub installation token request failed: %s",
            type(exc).__name__,
        )
        raise GitHubAPIError("Unable to obtain GitHub installation access token.") from exc

    if response.status_code in {401, 404}:
        raise GitHubAPIError(
            "GitHub App installation was not found or has been revoked."
        )
    if response.status_code == 403:
        raise GitHubAPIError(
            "GitHub App does not have permission to create an installation token."
        )
    if response.status_code == 429:
        raise GitHubAPIError(
            "GitHub rate limit exceeded while creating an installation token."
        )
    if response.status_code >= 500:
        raise GitHubAPIError(
            "GitHub could not create an installation token due to a server error."
        )
    if response.status_code >= 400:
        logger.warning(
            "GitHub installation token request returned HTTP %s",
            response.status_code,
        )
        raise GitHubAPIError("GitHub denied installation token generation.")
    try:
        data = response.json()
    except ValueError as exc:
        raise GitHubAPIError("GitHub returned an invalid installation token response.") from exc
    token = data.get("token") if isinstance(data, dict) else None
    if not token or not isinstance(token, str):
        raise GitHubAPIError("GitHub did not return a valid installation token.")
    return token


def list_installation_repositories(
    installation_id: int,
    query: str | None = None,
) -> list[dict[str, Any]]:
    token = create_installation_access_token(installation_id)
    base_url = settings.GITHUB_API_BASE_URL.rstrip("/")
    try:
        with httpx.Client(timeout=_GITHUB_API_TIMEOUT) as client:
            response = client.get(
                f"{base_url}/installation/repositories",
                params={"per_page": 100},
                headers=_github_headers(token),
            )
    except httpx.HTTPError as exc:
        logger.warning("GitHub repository listing request failed: %s", type(exc).__name__)
        raise GitHubAPIError("Unable to retrieve repositories from GitHub.") from exc

    if response.status_code >= 400:
        logger.warning("GitHub repository listing returned HTTP %s", response.status_code)
        raise GitHubAPIError("GitHub rejected the repository listing request.")

    raw_repos = response.json().get("repositories", [])
    needle = (query or "").strip().lower()
    items: list[dict[str, Any]] = []
    for repo in raw_repos:
        full_name = str(repo.get("full_name") or "")
        owner_login = str((repo.get("owner") or {}).get("login") or "")
        name = str(repo.get("name") or "")
        if needle and needle not in full_name.lower() and needle not in name.lower():
            continue
        items.append(
            {
                "github_repository_id": int(repo["id"]),
                "repository_full_name": full_name,
                "owner": owner_login,
                "name": name,
                "default_branch": repo.get("default_branch"),
                "private": bool(repo.get("private", False)),
            }
        )
    return items


def upsert_github_connection(
    db: Session,
    *,
    organization_id: int,
    user: User,
    installation_data: dict[str, Any],
) -> IntegrationConnection:
    installation_id = int(installation_data["id"])
    account = installation_data.get("account") or {}
    external_account_id = str(account.get("id") or installation_id)
    display_name = str(account.get("login") or f"installation-{installation_id}")
    account_type = str(account.get("type") or "") or None
    permissions = installation_data.get("permissions") or {}
    credential_ref = f"{_CREDENTIAL_PREFIX}{installation_id}"

    connection = (
        db.query(IntegrationConnection)
        .filter_by(
            organization_id=organization_id,
            provider=IntegrationProvider.GITHUB.value,
            external_account_id=external_account_id,
        )
        .first()
    )
    if connection is None:
        connection = IntegrationConnection(
            organization_id=organization_id,
            connected_by=user.id,
            provider=IntegrationProvider.GITHUB.value,
            external_account_id=external_account_id,
            external_account_type=account_type,
            display_name=display_name,
            granted_scopes=permissions,
            connection_status="active",
            credential_reference=credential_ref,
        )
        db.add(connection)
        db.flush()
    else:
        connection.connected_by = user.id
        connection.external_account_type = account_type
        connection.display_name = display_name
        connection.granted_scopes = permissions
        connection.connection_status = "active"
        connection.credential_reference = credential_ref
        connection.updated_at = _utc_now()
        db.flush()

    record_audit_log(
        db,
        organization_id=organization_id,
        actor_id=user.id,
        action="integration.github.connected",
        resource_type="integration_connection",
        resource_id=str(connection.id),
        after_state={
            "provider": IntegrationProvider.GITHUB.value,
            "external_account_id": external_account_id,
            "external_account_type": account_type,
            "display_name": display_name,
            "connection_status": "active",
        },
    )
    return connection


def get_github_connection_for_org(
    db: Session,
    connection_id: int,
    user: User,
    *,
    require_manager: bool = False,
) -> IntegrationConnection:
    connection = db.get(IntegrationConnection, connection_id)
    if connection is None or connection.provider != IntegrationProvider.GITHUB.value:
        raise HTTPException(status_code=404, detail="GitHub integration not found.")
    if require_manager:
        require_org_manager(db, connection.organization_id, user)
    else:
        require_org_member(db, connection.organization_id, user)
    return connection


def link_repository_to_project(
    db: Session,
    *,
    project: Project,
    connection: IntegrationConnection,
    github_repository_id: int,
    user: User,
) -> IntegrationRepository:
    if connection.organization_id != project.organization_id:
        raise HTTPException(status_code=404, detail="Resource not found.")
    if connection.connection_status != "active":
        raise HTTPException(status_code=409, detail="GitHub integration is disconnected.")

    existing = (
        db.query(IntegrationRepository)
        .filter_by(
            project_id=project.id,
            github_repository_id=github_repository_id,
        )
        .first()
    )
    if existing is not None and existing.is_active:
        raise HTTPException(
            status_code=409,
            detail="Repository is already connected to this project.",
        )

    installation_id = extract_installation_id(connection)
    repos = list_installation_repositories(installation_id)
    matched = next(
        (repo for repo in repos if repo["github_repository_id"] == github_repository_id),
        None,
    )
    if matched is None:
        raise HTTPException(
            status_code=404,
            detail="Repository is not accessible to this GitHub installation.",
        )

    if existing is not None:
        existing.integration_connection_id = connection.id
        existing.repository_full_name = matched["repository_full_name"]
        existing.owner = matched["owner"]
        existing.name = matched["name"]
        existing.default_branch = matched["default_branch"]
        existing.is_active = True
        existing.updated_at = _utc_now()
        repo_record = existing
    else:
        repo_record = IntegrationRepository(
            integration_connection_id=connection.id,
            project_id=project.id,
            github_repository_id=matched["github_repository_id"],
            repository_full_name=matched["repository_full_name"],
            owner=matched["owner"],
            name=matched["name"],
            default_branch=matched["default_branch"],
            is_active=True,
        )
        db.add(repo_record)
    db.flush()

    record_audit_log(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=user.id,
        action="integration.github.repository_linked",
        resource_type="integration_repository",
        resource_id=str(repo_record.id),
        after_state={
            "integration_connection_id": connection.id,
            "github_repository_id": repo_record.github_repository_id,
            "repository_full_name": repo_record.repository_full_name,
        },
    )
    return repo_record

