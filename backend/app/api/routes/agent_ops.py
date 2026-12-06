import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.db.models import (
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationRepository,
    Project,
    User,
)
from app.schemas.repository_intelligence import (
    AgentRunListResponse,
    AgentRunResponse,
    RepositoryScanRequest,
)
from app.services.github_integration import (
    GitHubAPIError,
    GitHubConfigurationError,
    extract_installation_id,
)
from app.services.github_sync import GitHubSyncError
from app.services.project_operations import get_project, require_project_member
from app.services.repository_analysis import analyze_repository_async
from app.services.repository_tools import fetch_repository_snapshot
from app.services.scan_deadline import (
    FAILURE_PERSISTENCE_RESERVE_SECONDS,
    MAX_SCAN_DURATION_SECONDS,
    ScanDeadline,
)


logger = logging.getLogger(__name__)
router = APIRouter(tags=["agent operations"])
_SCAN_GOAL_PREFIX = "Repository intelligence scan for "
_MAX_DB_STATEMENT_TIMEOUT_SECONDS = 2.0
_MAX_STALE_RUNS_FINALIZED_PER_LIST = 3


def _idempotency_key(key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"repo-scan:{digest}"


def _request_fingerprint(project_id: int, repository_id: int, llm_consent: bool) -> str:
    raw = json.dumps(
        {
            "project_id": project_id,
            "repository_id": repository_id,
            "llm_consent": llm_consent,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _authorized_repository(
    db: Session,
    *,
    project_id: int,
    repository_id: int,
    user: User,
) -> tuple[Project, IntegrationRepository, int]:
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    repository = (
        db.query(IntegrationRepository)
        .filter_by(
            id=repository_id,
            project_id=project_id,
            is_active=True,
        )
        .first()
    )
    if repository is None:
        raise HTTPException(status_code=404, detail="Repository association not found.")

    connection = db.get(IntegrationConnection, repository.integration_connection_id)
    if (
        connection is None
        or connection.provider != IntegrationProvider.GITHUB.value
        or connection.organization_id != project.organization_id
    ):
        raise HTTPException(status_code=404, detail="GitHub integration not found.")
    if connection.connection_status != "active":
        raise HTTPException(status_code=409, detail="GitHub integration is disconnected.")

    try:
        installation_id = extract_installation_id(connection)
    except HTTPException as exc:
        raise HTTPException(status_code=502, detail="Stored GitHub connection is invalid.") from exc
    return project, repository, installation_id


def _event(
    run_id: int,
    *,
    event_type: str,
    payload: dict,
) -> AgentEvent:
    return AgentEvent(
        agent_run_id=run_id,
        event_type=event_type,
        event_payload=payload,
        sequence_number=1 if event_type == "repository_scan_started" else 2,
    )


def _same_request(
    run: AgentRun,
    *,
    project_id: int,
    requested_by: int,
    fingerprint: str,
) -> bool:
    return (
        run.project_id == project_id
        and run.requested_by == requested_by
        and isinstance(run.execution_plan, dict)
        and run.execution_plan.get("request_fingerprint") == fingerprint
    )


def _existing_run(
    db: Session,
    *,
    organization_id: int,
    key: str,
    project_id: int,
    requested_by: int,
    fingerprint: str,
) -> AgentRun | None:
    run = (
        db.query(AgentRun)
        .filter_by(organization_id=organization_id, idempotency_key=key)
        .first()
    )
    if run is None:
        return None
    if not _same_request(
        run,
        project_id=project_id,
        requested_by=requested_by,
        fingerprint=fingerprint,
    ):
        raise HTTPException(
            status_code=409,
            detail="Idempotency key was already used for a different request.",
        )
    return run


def _apply_statement_timeout(db: Session, timeout_seconds: float) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    timeout_ms = max(
        1,
        int(min(_MAX_DB_STATEMENT_TIMEOUT_SECONDS, timeout_seconds) * 1000),
    )
    db.execute(
        text("SELECT set_config('statement_timeout', :timeout, true)"),
        {"timeout": f"{timeout_ms}ms"},
    )


def _run_is_stale(run: AgentRun) -> bool:
    if run.started_at is None:
        return True
    started_at = run.started_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return (
        datetime.now(timezone.utc) - started_at
    ).total_seconds() > MAX_SCAN_DURATION_SECONDS


def _finalize_stale_run(
    db: Session,
    run: AgentRun,
    deadline: ScanDeadline,
) -> AgentRunResponse:
    response = _mark_failed(
        db,
        run.id,
        "Repository scan was interrupted before completion.",
        deadline,
    )
    if response is None:
        raise HTTPException(status_code=404, detail="Repository scan not found.")
    return response


def _mark_failed(
    db: Session,
    run_id: int,
    summary: str,
    deadline: ScanDeadline,
) -> AgentRunResponse | None:
    timeout_seconds = min(
        FAILURE_PERSISTENCE_RESERVE_SECONDS,
        deadline.finalization_remaining(),
    )
    _apply_statement_timeout(db, timeout_seconds)
    run = db.get(AgentRun, run_id)
    if run is None:
        return None
    if run.status != AgentRunStatus.RUNNING:
        response = AgentRunResponse.model_validate(run)
        db.commit()
        return response
    plan = run.execution_plan if isinstance(run.execution_plan, dict) else {}
    run.result = {
        "partial": True,
        "repository_id": plan.get("repository_id"),
        "repository": plan.get("repository"),
        "default_branch": plan.get("default_branch"),
        "commit_sha": plan.get("commit_sha"),
        "files_inspected": plan.get("files_inspected", []),
        "files_skipped": plan.get("files_skipped", []),
        "files_skipped_count": plan.get("files_skipped_count", 0),
        "total_retrieved_bytes": plan.get("total_retrieved_bytes", 0),
        "analysis_method": "deterministic",
        "model": None,
        "findings": [],
        "evidence": [],
        "remediation_suggestions": [],
        "limitations": [summary],
    }
    run.status = AgentRunStatus.FAILED
    run.error_summary = summary
    run.completed_at = datetime.now(timezone.utc)
    db.add(
        _event(
            run.id,
            event_type="repository_scan_failed",
            payload={"error_summary": summary},
        )
    )
    response = AgentRunResponse.model_validate(run)
    db.commit()
    return response


@router.post(
    "/api/projects/{project_id}/agent-ops/scans",
    response_model=AgentRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_repository_scan(
    project_id: int,
    payload: RepositoryScanRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    deadline = ScanDeadline.start()
    _apply_statement_timeout(db, deadline.work_remaining())
    project, repository, installation_id = _authorized_repository(
        db,
        project_id=project_id,
        repository_id=payload.repository_id,
        user=current_user,
    )
    repository_id = repository.id
    github_repository_id = repository.github_repository_id
    repository_full_name = repository.repository_full_name
    owner = repository.owner
    name = repository.name
    organization_id = project.organization_id
    hashed_key = _idempotency_key(payload.idempotency_key)
    fingerprint = _request_fingerprint(project_id, repository_id, payload.llm_consent)

    existing = _existing_run(
        db,
        organization_id=organization_id,
        key=hashed_key,
        project_id=project_id,
        requested_by=current_user.id,
        fingerprint=fingerprint,
    )
    if existing is not None:
        if (
            existing.status == AgentRunStatus.RUNNING
            and _run_is_stale(existing)
        ):
            response = _mark_failed(
                db,
                existing.id,
                "Repository scan was interrupted before completion.",
                deadline,
            )
            if response is None:
                raise HTTPException(status_code=404, detail="Repository scan not found.")
            return response
        response = AgentRunResponse.model_validate(existing)
        db.commit()
        return response

    run = AgentRun(
        organization_id=organization_id,
        project_id=project_id,
        requested_by=current_user.id,
        goal=f"{_SCAN_GOAL_PREFIX}{repository_full_name}",
        status=AgentRunStatus.RUNNING,
        execution_plan={
            "type": "repository_intelligence",
            "repository_id": repository_id,
            "repository": repository_full_name,
            "llm_consent": payload.llm_consent,
            "default_branch": repository.default_branch,
            "commit_sha": None,
            "files_inspected": [],
            "files_skipped": [],
            "files_skipped_count": 0,
            "total_retrieved_bytes": 0,
            "request_fingerprint": fingerprint,
        },
        idempotency_key=hashed_key,
        started_at=datetime.now(timezone.utc),
    )
    db.add(run)
    try:
        _apply_statement_timeout(db, deadline.work_remaining())
        db.flush()
        run_id = run.id
        db.add(
            _event(
                run.id,
                event_type="repository_scan_started",
                payload={
                    "repository_id": repository_id,
                    "llm_consent": payload.llm_consent,
                },
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        _apply_statement_timeout(db, deadline.work_remaining())
        concurrent = _existing_run(
            db,
            organization_id=organization_id,
            key=hashed_key,
            project_id=project_id,
            requested_by=current_user.id,
            fingerprint=fingerprint,
        )
        if concurrent is None:
            raise HTTPException(
                status_code=409,
                detail="A scan with this idempotency key could not be created.",
            ) from None
        response = AgentRunResponse.model_validate(concurrent)
        db.commit()
        return response

    try:
        async with asyncio.timeout(deadline.work_remaining()):
            snapshot = await fetch_repository_snapshot(
                repository_id=repository_id,
                github_repository_id=github_repository_id,
                owner=owner,
                name=name,
                installation_id=installation_id,
                deadline=deadline,
            )
        _apply_statement_timeout(db, deadline.work_remaining())
        run = db.get(AgentRun, run_id)
        if run is None:
            raise RuntimeError("The scan run disappeared before analysis.")
        plan = dict(run.execution_plan or {})
        plan.update(
            {
                "default_branch": snapshot.default_branch,
                "commit_sha": snapshot.commit_sha,
                "files_inspected": [file.path for file in snapshot.files],
                "files_skipped": [item for item in snapshot.skipped],
                "files_skipped_count": snapshot.skipped_count,
                "total_retrieved_bytes": snapshot.retrieved_bytes,
            }
        )
        run.execution_plan = plan
        db.commit()

        async with asyncio.timeout(deadline.work_remaining()):
            report = await analyze_repository_async(
                snapshot,
                llm_consent=payload.llm_consent,
                deadline=deadline,
            )
        persisted_report = report.model_dump(mode="json")
        _apply_statement_timeout(db, deadline.work_remaining())
        run = db.get(AgentRun, run_id)
        if run is None:
            raise RuntimeError("The scan run disappeared before completion.")
        run.result = persisted_report
        run.status = AgentRunStatus.COMPLETED
        run.completed_at = datetime.now(timezone.utc)
        db.add(
            _event(
                run_id,
                event_type="repository_scan_completed",
                payload={
                    "files_inspected": len(report.files_inspected),
                    "files_skipped": report.files_skipped_count,
                    "findings": len(report.findings),
                    "analysis_method": report.analysis_method,
                },
            )
        )
        response = AgentRunResponse.model_validate(run)
        db.commit()
        return response
    except asyncio.CancelledError:
        db.rollback()
        _mark_failed(
            db,
            run_id,
            "Repository scan was interrupted before completion.",
            deadline,
        )
        raise
    except TimeoutError:
        db.rollback()
        _mark_failed(
            db,
            run_id,
            "Repository scan exceeded its end-to-end deadline.",
            deadline,
        )
        raise HTTPException(
            status_code=504,
            detail="Repository scan exceeded its end-to-end deadline.",
        ) from None
    except GitHubConfigurationError as exc:
        db.rollback()
        _mark_failed(db, run_id, "GitHub App configuration is unavailable.", deadline)
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except GitHubSyncError as exc:
        db.rollback()
        _mark_failed(db, run_id, str(exc), deadline)
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    except GitHubAPIError as exc:
        db.rollback()
        _mark_failed(db, run_id, "GitHub repository inspection failed.", deadline)
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Exception as exc:
        db.rollback()
        _mark_failed(
            db,
            run_id,
            "Repository scan failed due to an internal error.",
            deadline,
        )
        logger.error(
            "Repository scan failed: run_id=%s error_type=%s",
            run_id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Repository scan failed due to an internal error.",
        ) from None


@router.get(
    "/api/projects/{project_id}/agent-ops/scans",
    response_model=AgentRunListResponse,
)
def list_repository_scans(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
):
    project = get_project(db, project_id, current_user)
    require_project_member(db, project_id, current_user)
    runs = (
        db.query(AgentRun)
        .filter(
            AgentRun.project_id == project.id,
            AgentRun.organization_id == project.organization_id,
            AgentRun.goal.like(f"{_SCAN_GOAL_PREFIX}%"),
        )
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = {
        run.id: AgentRunResponse.model_validate(run)
        for run in runs
    }
    deadline = ScanDeadline.start()
    finalized = 0
    for run in runs:
        if (
            finalized < _MAX_STALE_RUNS_FINALIZED_PER_LIST
            and run.status == AgentRunStatus.RUNNING
            and _run_is_stale(run)
        ):
            items[run.id] = _finalize_stale_run(db, run, deadline)
            finalized += 1
    return AgentRunListResponse(
        items=[items[run.id] for run in runs],
        limit=limit,
        offset=offset,
    )


@router.get(
    "/api/projects/{project_id}/agent-ops/scans/{run_id}",
    response_model=AgentRunResponse,
)
def get_repository_scan(
    project_id: int,
    run_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    project = get_project(db, project_id, current_user)
    require_project_member(db, project_id, current_user)
    run = (
        db.query(AgentRun)
        .filter(
            AgentRun.id == run_id,
            AgentRun.project_id == project.id,
            AgentRun.organization_id == project.organization_id,
            AgentRun.goal.like(f"{_SCAN_GOAL_PREFIX}%"),
        )
        .first()
    )
    if run is None:
        raise HTTPException(status_code=404, detail="Repository scan not found.")
    if run.status == AgentRunStatus.RUNNING and _run_is_stale(run):
        return _finalize_stale_run(db, run, ScanDeadline.start())
    return run
