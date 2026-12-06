import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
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
    Project,
    User,
)
from app.services.github_integration import (
    GitHubAPIError,
    GitHubConfigurationError,
    _github_headers,
    create_installation_access_token,
    extract_installation_id,
    record_audit_log,
)


logger = logging.getLogger(__name__)

_LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
_STALE_RUNNING_MINUTES = 15
_MAX_RATE_LIMIT_SLEEP_SECONDS = 5.0


class GitHubSyncError(RuntimeError):
    """Raised when repository synchronization fails."""

    def __init__(self, message: str, *, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_gh_datetime(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    match = _LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


def _compute_rate_limit_wait(response: httpx.Response) -> float | None:
    retry_after = response.headers.get("Retry-After")
    if retry_after and retry_after.isdigit():
        return float(retry_after)
    if response.headers.get("X-RateLimit-Remaining") == "0":
        reset_raw = response.headers.get("X-RateLimit-Reset")
        if reset_raw and reset_raw.isdigit():
            wait = max(0.0, float(int(reset_raw) - int(_utc_now().timestamp())))
            return wait
        return 1.0
    return None


def _github_get(
    client: httpx.Client,
    url: str,
    token: str,
    *,
    params: dict[str, Any] | None = None,
    allow_409_empty: bool = False,
    max_retries: int | None = None,
) -> tuple[Any, str | None]:
    retry_count = (
        max(0, int(settings.GITHUB_SYNC_MAX_RETRIES))
        if max_retries is None
        else max(0, int(max_retries))
    )
    headers = _github_headers(token)

    for attempt in range(retry_count + 1):
        try:
            response = client.get(url, params=params if attempt == 0 or "?" not in url else None, headers=headers)
        except httpx.TimeoutException as exc:
            if attempt < retry_count:
                time.sleep(min(2.0 ** attempt * 0.2, 2.0))
                continue
            raise GitHubSyncError("GitHub API request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            if attempt < retry_count:
                time.sleep(min(2.0 ** attempt * 0.2, 2.0))
                continue
            raise GitHubSyncError("Unable to reach GitHub API.", status_code=502) from exc

        status = response.status_code
        if status == 409 and allow_409_empty:
            return [], None

        if status == 401:
            raise GitHubSyncError("GitHub installation token was rejected or expired.", status_code=502)

        if status == 403:
            wait = _compute_rate_limit_wait(response)
            if wait is not None:
                if wait <= _MAX_RATE_LIMIT_SLEEP_SECONDS and attempt < retry_count:
                    time.sleep(wait)
                    continue
                raise GitHubSyncError("GitHub API rate limit exceeded. Please retry later.", status_code=429)
            raise GitHubSyncError("GitHub App lacks permission to access this repository.", status_code=403)

        if status == 429:
            wait = _compute_rate_limit_wait(response) or (2.0 ** attempt * 0.5)
            if wait <= _MAX_RATE_LIMIT_SLEEP_SECONDS and attempt < retry_count:
                time.sleep(wait)
                continue
            raise GitHubSyncError("GitHub API rate limit exceeded. Please retry later.", status_code=429)

        if status == 404:
            raise GitHubSyncError("GitHub repository was not found or is no longer accessible.", status_code=404)

        if status == 422:
            raise GitHubSyncError("GitHub rejected the synchronization query parameters.", status_code=422)

        if status >= 500:
            if attempt < retry_count:
                time.sleep(min(2.0 ** attempt * 0.2, 2.0))
                continue
            raise GitHubSyncError(f"GitHub API returned server error HTTP {status}.", status_code=502)

        if status >= 400:
            raise GitHubSyncError(f"GitHub API returned HTTP {status}.", status_code=502)

        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubSyncError("GitHub API returned malformed JSON.", status_code=502) from exc

        next_url = _parse_next_link(response.headers.get("Link"))
        return payload, next_url

    raise GitHubSyncError("GitHub API synchronization failed after retries.", status_code=502)


def _fetch_paginated_list(
    client: httpx.Client,
    initial_url: str,
    token: str,
    *,
    params: dict[str, Any] | None = None,
    cap: int,
    stop_when=None,
) -> tuple[list[dict[str, Any]], bool]:
    cap = max(1, int(cap))
    items: list[dict[str, Any]] = []
    capped = False
    next_url: str | None = initial_url
    current_params = params

    while next_url:
        payload, link_next = _github_get(client, next_url, token, params=current_params)
        current_params = None
        if not isinstance(payload, list):
            raise GitHubSyncError("GitHub API returned an unexpected response format.", status_code=502)
        if not payload:
            break

        should_stop = False
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            if stop_when is not None and stop_when(entry):
                should_stop = True
                break
            items.append(entry)
            if len(items) >= cap:
                capped = bool(link_next)
                should_stop = True
                break

        if should_stop:
            if len(items) >= cap and link_next:
                capped = True
            break
        next_url = link_next

    return items, capped


def get_or_create_sync_state(
    db: Session,
    repo: IntegrationRepository,
) -> GitHubRepositorySyncState:
    state = (
        db.query(GitHubRepositorySyncState)
        .filter_by(
            integration_connection_id=repo.integration_connection_id,
            github_repository_id=repo.github_repository_id,
        )
        .first()
    )
    if state is None:
        state = GitHubRepositorySyncState(
            integration_connection_id=repo.integration_connection_id,
            github_repository_id=repo.github_repository_id,
            repository_full_name=repo.repository_full_name,
            owner=repo.owner,
            name=repo.name,
            default_branch=repo.default_branch,
            sync_status="idle",
        )
        db.add(state)
        db.flush()
    return state


def _upsert_issue(
    db: Session,
    sync_state: GitHubRepositorySyncState,
    raw: dict[str, Any],
) -> tuple[bool, bool]:
    gh_id = int(raw["id"])
    updated_at = _parse_gh_datetime(raw.get("updated_at"))
    labels = [
        str(lbl.get("name"))
        for lbl in (raw.get("labels") or [])
        if isinstance(lbl, dict) and lbl.get("name")
    ]
    assignees = [
        str(user.get("login"))
        for user in (raw.get("assignees") or [])
        if isinstance(user, dict) and user.get("login")
    ]
    author_login = str((raw.get("user") or {}).get("login") or "") or None
    title = str(raw.get("title") or "")[:512]
    state_val = str(raw.get("state") or "open")[:32]
    body = raw.get("body")
    html_url = str(raw.get("html_url") or "")[:1024]

    existing = (
        db.query(GitHubIssue)
        .filter_by(sync_state_id=sync_state.id, github_issue_id=gh_id)
        .first()
    )
    if existing is None:
        db.add(
            GitHubIssue(
                sync_state_id=sync_state.id,
                github_issue_id=gh_id,
                issue_number=int(raw["number"]),
                title=title,
                body=body,
                state=state_val,
                labels=labels,
                assignees=assignees,
                author_login=author_login,
                github_created_at=_parse_gh_datetime(raw.get("created_at")),
                github_updated_at=updated_at,
                github_closed_at=_parse_gh_datetime(raw.get("closed_at")),
                html_url=html_url,
                is_deleted=False,
            )
        )
        return True, False

    if (
        _as_utc(existing.github_updated_at) == updated_at
        and existing.title == title
        and existing.state == state_val
        and existing.body == body
    ):
        return False, False

    existing.issue_number = int(raw["number"])
    existing.title = title
    existing.body = body
    existing.state = state_val
    existing.labels = labels
    existing.assignees = assignees
    existing.author_login = author_login
    existing.github_created_at = _parse_gh_datetime(raw.get("created_at"))
    existing.github_updated_at = updated_at
    existing.github_closed_at = _parse_gh_datetime(raw.get("closed_at"))
    existing.html_url = html_url
    existing.is_deleted = False
    existing.updated_at = _utc_now()
    return False, True


def _upsert_pull_request(
    db: Session,
    sync_state: GitHubRepositorySyncState,
    raw: dict[str, Any],
) -> tuple[GitHubPullRequest, bool, bool]:
    gh_id = int(raw["id"])
    updated_at = _parse_gh_datetime(raw.get("updated_at"))
    merged_at = _parse_gh_datetime(raw.get("merged_at"))
    merged_flag = bool(raw.get("merged", False) or merged_at is not None)
    assignees = [
        str(user.get("login"))
        for user in (raw.get("assignees") or [])
        if isinstance(user, dict) and user.get("login")
    ]
    requested_reviewers = [
        str(user.get("login"))
        for user in (raw.get("requested_reviewers") or [])
        if isinstance(user, dict) and user.get("login")
    ]
    author_login = str((raw.get("user") or {}).get("login") or "") or None
    base_branch = str(((raw.get("base") or {}).get("ref")) or "") or None
    head_branch = str(((raw.get("head") or {}).get("ref")) or "") or None
    title = str(raw.get("title") or "")[:512]
    state_val = str(raw.get("state") or "open")[:32]
    body = raw.get("body")
    draft = bool(raw.get("draft", False))
    html_url = str(raw.get("html_url") or "")[:1024]

    existing = (
        db.query(GitHubPullRequest)
        .filter_by(sync_state_id=sync_state.id, github_pr_id=gh_id)
        .first()
    )
    if existing is None:
        pr = GitHubPullRequest(
            sync_state_id=sync_state.id,
            github_pr_id=gh_id,
            pr_number=int(raw["number"]),
            title=title,
            body=body,
            state=state_val,
            draft=draft,
            author_login=author_login,
            assignees=assignees,
            requested_reviewers=requested_reviewers,
            base_branch=base_branch,
            head_branch=head_branch,
            merged=merged_flag,
            github_created_at=_parse_gh_datetime(raw.get("created_at")),
            github_updated_at=updated_at,
            github_closed_at=_parse_gh_datetime(raw.get("closed_at")),
            github_merged_at=merged_at,
            html_url=html_url,
        )
        db.add(pr)
        db.flush()
        return pr, True, False

    if (
        _as_utc(existing.github_updated_at) == updated_at
        and existing.title == title
        and existing.state == state_val
        and existing.merged == merged_flag
        and existing.body == body
    ):
        return existing, False, False

    existing.pr_number = int(raw["number"])
    existing.title = title
    existing.body = body
    existing.state = state_val
    existing.draft = draft
    existing.author_login = author_login
    existing.assignees = assignees
    existing.requested_reviewers = requested_reviewers
    existing.base_branch = base_branch
    existing.head_branch = head_branch
    existing.merged = merged_flag
    existing.github_created_at = _parse_gh_datetime(raw.get("created_at"))
    existing.github_updated_at = updated_at
    existing.github_closed_at = _parse_gh_datetime(raw.get("closed_at"))
    existing.github_merged_at = merged_at
    existing.html_url = html_url
    existing.updated_at = _utc_now()
    return existing, False, True


def _upsert_commit(
    db: Session,
    sync_state: GitHubRepositorySyncState,
    raw: dict[str, Any],
    branch: str | None,
) -> tuple[bool, bool]:
    sha = str(raw["sha"])[:64]
    commit_obj = raw.get("commit") or {}
    author_obj = commit_obj.get("author") or {}
    committer_obj = commit_obj.get("committer") or {}
    message = str(commit_obj.get("message") or "")
    committed_at = _parse_gh_datetime(committer_obj.get("date") or author_obj.get("date"))
    html_url = str(raw.get("html_url") or "")[:1024]

    existing = (
        db.query(GitHubCommit)
        .filter_by(sync_state_id=sync_state.id, sha=sha)
        .first()
    )
    if existing is None:
        db.add(
            GitHubCommit(
                sync_state_id=sync_state.id,
                sha=sha,
                message=message,
                author_name=str(author_obj.get("name") or "")[:255] or None,
                author_email=str(author_obj.get("email") or "")[:255] or None,
                committer_name=str(committer_obj.get("name") or "")[:255] or None,
                committer_email=str(committer_obj.get("email") or "")[:255] or None,
                committed_at=committed_at,
                html_url=html_url,
                branch=branch,
            )
        )
        return True, False

    if existing.branch != branch and branch:
        existing.branch = branch
        existing.updated_at = _utc_now()
        return False, True
    return False, False


def _upsert_review(
    db: Session,
    sync_state: GitHubRepositorySyncState,
    pr: GitHubPullRequest,
    raw: dict[str, Any],
) -> tuple[bool, bool]:
    gh_review_id = int(raw["id"])
    reviewer_login = str((raw.get("user") or {}).get("login") or "") or None
    state_val = str(raw.get("state") or "COMMENTED")[:64]
    body = raw.get("body")
    submitted_at = _parse_gh_datetime(raw.get("submitted_at"))
    commit_sha = str(raw.get("commit_id") or "")[:64] or None
    html_url = str(raw.get("html_url") or "")[:1024] or None

    existing = (
        db.query(GitHubPullRequestReview)
        .filter_by(sync_state_id=sync_state.id, github_review_id=gh_review_id)
        .first()
    )
    if existing is None:
        db.add(
            GitHubPullRequestReview(
                sync_state_id=sync_state.id,
                pull_request_id=pr.id,
                github_review_id=gh_review_id,
                reviewer_login=reviewer_login,
                state=state_val,
                body=body,
                submitted_at=submitted_at,
                commit_sha=commit_sha,
                html_url=html_url,
            )
        )
        return True, False

    if (
        existing.state == state_val
        and existing.body == body
        and _as_utc(existing.submitted_at) == submitted_at
    ):
        return False, False

    existing.pull_request_id = pr.id
    existing.reviewer_login = reviewer_login
    existing.state = state_val
    existing.body = body
    existing.submitted_at = submitted_at
    existing.commit_sha = commit_sha
    existing.html_url = html_url
    existing.updated_at = _utc_now()
    return False, True


def synchronize_repository(
    db: Session,
    *,
    project: Project,
    repo: IntegrationRepository,
    user: User,
) -> tuple[GitHubSyncRun, GitHubRepositorySyncState]:
    connection = db.get(IntegrationConnection, repo.integration_connection_id)
    if (
        connection is None
        or connection.provider != IntegrationProvider.GITHUB.value
        or connection.organization_id != project.organization_id
    ):
        raise HTTPException(status_code=404, detail="GitHub integration not found.")
    if connection.connection_status != "active":
        raise HTTPException(status_code=409, detail="GitHub integration is disconnected.")

    sync_state = get_or_create_sync_state(db, repo)
    now = _utc_now()
    if sync_state.sync_status == "running":
        last_attempt = _as_utc(sync_state.last_attempted_sync_at)
        if last_attempt is None or (now - last_attempt) < timedelta(minutes=_STALE_RUNNING_MINUTES):
            raise HTTPException(
                status_code=409,
                detail="A synchronization is already in progress for this repository.",
            )

    is_incremental = bool(sync_state.last_successful_sync_at and sync_state.issues_cursor)
    sync_state.sync_status = "running"
    sync_state.last_attempted_sync_at = now
    sync_state.last_error_summary = None

    sync_run = GitHubSyncRun(
        sync_state_id=sync_state.id,
        integration_repository_id=repo.id,
        triggered_by=user.id,
        started_at=now,
        status="running",
        is_incremental=is_incremental,
    )
    db.add(sync_run)
    db.commit()

    imported_count = 0
    updated_count = 0
    issues_synced = 0
    prs_synced = 0
    commits_synced = 0
    reviews_synced = 0
    capped = False

    try:
        installation_id = extract_installation_id(connection)
        token = create_installation_access_token(installation_id)
        base_url = settings.GITHUB_API_BASE_URL.rstrip("/")

        with httpx.Client(timeout=float(settings.GITHUB_SYNC_TIMEOUT_SECONDS)) as client:
            # 1. Repository metadata
            repo_meta, _ = _github_get(
                client,
                f"{base_url}/repos/{repo.owner}/{repo.name}",
                token,
            )
            if not isinstance(repo_meta, dict):
                raise GitHubSyncError("GitHub returned malformed repository metadata.", status_code=502)

            default_branch = str(repo_meta.get("default_branch") or repo.default_branch or "main")
            full_name = str(repo_meta.get("full_name") or repo.repository_full_name)
            owner_login = str((repo_meta.get("owner") or {}).get("login") or repo.owner)
            repo_name = str(repo_meta.get("name") or repo.name)

            repo.default_branch = default_branch
            repo.repository_full_name = full_name
            repo.owner = owner_login
            repo.name = repo_name
            sync_state.default_branch = default_branch
            sync_state.repository_full_name = full_name
            sync_state.owner = owner_login
            sync_state.name = repo_name

            # 2. Issues (exclude pull_request objects)
            issue_params: dict[str, Any] = {
                "state": "all",
                "sort": "updated",
                "direction": "desc",
                "per_page": 100,
            }
            if is_incremental and sync_state.issues_cursor:
                issue_params["since"] = sync_state.issues_cursor

            raw_issues, issues_capped = _fetch_paginated_list(
                client,
                f"{base_url}/repos/{owner_login}/{repo_name}/issues",
                token,
                params=issue_params,
                cap=int(settings.GITHUB_SYNC_MAX_ISSUES),
            )
            capped = capped or issues_capped
            max_issue_updated = _parse_gh_datetime(sync_state.issues_cursor)
            for item in raw_issues:
                if "pull_request" in item:
                    continue
                ins, upd = _upsert_issue(db, sync_state, item)
                if ins:
                    imported_count += 1
                elif upd:
                    updated_count += 1
                issues_synced += 1
                item_upd = _parse_gh_datetime(item.get("updated_at"))
                if item_upd and (max_issue_updated is None or item_upd > max_issue_updated):
                    max_issue_updated = item_upd

            # 3. Pull requests
            pulls_cursor_dt = _parse_gh_datetime(sync_state.pulls_cursor) if is_incremental else None

            def _stop_pr_if_older(entry: dict[str, Any]) -> bool:
                if pulls_cursor_dt is None:
                    return False
                entry_upd = _parse_gh_datetime(entry.get("updated_at"))
                return entry_upd is not None and entry_upd <= pulls_cursor_dt

            raw_prs, prs_capped = _fetch_paginated_list(
                client,
                f"{base_url}/repos/{owner_login}/{repo_name}/pulls",
                token,
                params={
                    "state": "all",
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": 100,
                },
                cap=int(settings.GITHUB_SYNC_MAX_PRS),
                stop_when=_stop_pr_if_older,
            )
            capped = capped or prs_capped
            max_pr_updated = pulls_cursor_dt
            synced_pr_models: list[GitHubPullRequest] = []
            for item in raw_prs:
                pr_model, ins, upd = _upsert_pull_request(db, sync_state, item)
                synced_pr_models.append(pr_model)
                if ins:
                    imported_count += 1
                elif upd:
                    updated_count += 1
                prs_synced += 1
                item_upd = _parse_gh_datetime(item.get("updated_at"))
                if item_upd and (max_pr_updated is None or item_upd > max_pr_updated):
                    max_pr_updated = item_upd

            # 4. Commits (latest 100 from default branch)
            commit_cap = min(100, int(settings.GITHUB_SYNC_MAX_COMMITS))
            raw_commits, _ = _github_get(
                client,
                f"{base_url}/repos/{owner_login}/{repo_name}/commits",
                token,
                params={"sha": default_branch, "per_page": commit_cap},
                allow_409_empty=True,
            )
            if not isinstance(raw_commits, list):
                raise GitHubSyncError("GitHub returned malformed commits payload.", status_code=502)
            for item in raw_commits[:commit_cap]:
                if not isinstance(item, dict) or not item.get("sha"):
                    continue
                ins, upd = _upsert_commit(db, sync_state, item, default_branch)
                if ins:
                    imported_count += 1
                elif upd:
                    updated_count += 1
                commits_synced += 1
            if raw_commits and isinstance(raw_commits[0], dict) and raw_commits[0].get("sha"):
                sync_state.commits_cursor = str(raw_commits[0]["sha"])[:64]

            # 5. Pull request reviews for PRs imported/updated in this run
            for pr_model in synced_pr_models:
                raw_reviews, _ = _fetch_paginated_list(
                    client,
                    f"{base_url}/repos/{owner_login}/{repo_name}/pulls/{pr_model.pr_number}/reviews",
                    token,
                    params={"per_page": 100},
                    cap=500,
                )
                for r_item in raw_reviews:
                    ins, upd = _upsert_review(db, sync_state, pr_model, r_item)
                    if ins:
                        imported_count += 1
                    elif upd:
                        updated_count += 1
                    reviews_synced += 1

        db.flush()
        finished_at = _utc_now()
        final_status = "partial" if capped else "completed"

        sync_state.sync_status = final_status
        sync_state.last_successful_sync_at = finished_at
        sync_state.last_error_summary = (
            "Synchronization reached configured item cap; some older records were not fetched."
            if capped
            else None
        )
        if not capped:
            if max_issue_updated is not None:
                sync_state.issues_cursor = max_issue_updated.isoformat()
            elif sync_state.issues_cursor is None:
                sync_state.issues_cursor = finished_at.isoformat()
            if max_pr_updated is not None:
                sync_state.pulls_cursor = max_pr_updated.isoformat()
            elif sync_state.pulls_cursor is None:
                sync_state.pulls_cursor = finished_at.isoformat()

        sync_state.issue_count = db.query(GitHubIssue).filter_by(sync_state_id=sync_state.id, is_deleted=False).count()
        sync_state.pull_request_count = db.query(GitHubPullRequest).filter_by(sync_state_id=sync_state.id).count()
        sync_state.commit_count = db.query(GitHubCommit).filter_by(sync_state_id=sync_state.id).count()
        sync_state.review_count = db.query(GitHubPullRequestReview).filter_by(sync_state_id=sync_state.id).count()
        sync_state.updated_at = finished_at

        sync_run.status = final_status
        sync_run.completed_at = finished_at
        sync_run.imported_count = imported_count
        sync_run.updated_count = updated_count
        sync_run.issues_synced = issues_synced
        sync_run.pull_requests_synced = prs_synced
        sync_run.commits_synced = commits_synced
        sync_run.reviews_synced = reviews_synced
        sync_run.capped = capped
        sync_run.error_summary = sync_state.last_error_summary

        record_audit_log(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="integration.github.repository_synced",
            resource_type="integration_repository",
            resource_id=str(repo.id),
            after_state={
                "run_id": sync_run.id,
                "status": final_status,
                "imported_count": imported_count,
                "updated_count": updated_count,
                "capped": capped,
            },
        )
        db.commit()
        db.refresh(sync_run)
        db.refresh(sync_state)
        return sync_run, sync_state

    except (GitHubSyncError, GitHubAPIError, GitHubConfigurationError) as exc:
        db.rollback()
        err_msg = str(exc)
        status_code = exc.status_code if isinstance(exc, GitHubSyncError) else (
            503 if isinstance(exc, GitHubConfigurationError) else 502
        )
        _record_sync_failure(db, sync_state.id, sync_run.id, err_msg)
        raise HTTPException(status_code=status_code, detail=err_msg) from None
    except HTTPException:
        db.rollback()
        _record_sync_failure(db, sync_state.id, sync_run.id, "Synchronization interrupted.")
        raise
    except Exception:
        db.rollback()
        logger.exception("Unexpected error during GitHub repository sync for repo %s", repo.id)
        _record_sync_failure(db, sync_state.id, sync_run.id, "Unexpected synchronization failure.")
        raise HTTPException(status_code=502, detail="Repository synchronization failed.") from None


def _record_sync_failure(db: Session, sync_state_id: int, sync_run_id: int, message: str) -> None:
    now = _utc_now()
    state = db.get(GitHubRepositorySyncState, sync_state_id)
    run = db.get(GitHubSyncRun, sync_run_id)
    if state is not None:
        state.sync_status = "failed"
        state.last_error_summary = message
        state.updated_at = now
    if run is not None:
        run.status = "failed"
        run.completed_at = now
        run.error_summary = message
    db.commit()

