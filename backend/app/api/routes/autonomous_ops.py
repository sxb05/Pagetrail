from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.services import autonomous_engineering as ae
from app.services.github_integration import GitHubAPIError, GitHubConfigurationError
from app.services.project_operations import get_project

router = APIRouter(tags=["autonomous engineering"])


class InvestigateRequest(BaseModel):
    repository_id: int
    issue_number: int | None = None
    goal: str = Field(min_length=3, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=256)


class ApproveExecutionRequest(BaseModel):
    approval_id: int
    diff_text: str = Field(min_length=10, max_length=100_000)
    target_branch: str = Field(min_length=2, max_length=80)
    pr_title: str = Field(min_length=3, max_length=200)
    pr_body: str = Field(default="", max_length=4000)


class ValidationResultRequest(BaseModel):
    passed: bool
    tests: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = Field(default="", max_length=2000)


class PublishApprovalRequest(BaseModel):
    approval_id: int


def _handle_domain_error(exc: Exception) -> None:
    if isinstance(exc, ae.PatchValidationError):
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if isinstance(exc, (GitHubConfigurationError, GitHubAPIError)):
        raise HTTPException(status_code=502, detail=str(exc)) from None
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from None
    raise exc


@router.post("/api/projects/{project_id}/autonomous/investigate")
def start_investigation(
    project_id: int,
    payload: InvestigateRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.start_issue_investigation(
            db,
            user=current_user,
            project_id=project_id,
            repository_id=payload.repository_id,
            issue_number=payload.issue_number,
            goal=payload.goal,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.get("/api/projects/{project_id}/autonomous/runs")
def list_runs(
    project_id: int,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    return {"items": ae.list_autonomous_runs(db, project_id=project_id, user=current_user)}


@router.get("/api/projects/{project_id}/autonomous/runs/{run_id}")
def get_run(
    project_id: int,
    run_id: int,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    get_project(db, project_id, current_user)
    from app.db.models import AgentRun

    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise HTTPException(status_code=404, detail="Autonomous engineering run not found.")
    return ae.serialize_autonomous_run(db, run)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/approve-execution")
def approve_execution(
    project_id: int,
    run_id: int,
    payload: ApproveExecutionRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.approve_and_generate_patch(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
            approval_id=payload.approval_id,
            diff_text=payload.diff_text,
            target_branch=payload.target_branch,
            pr_title=payload.pr_title,
            pr_body=payload.pr_body,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/validate")
def dispatch_validation(
    project_id: int,
    run_id: int,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.dispatch_isolated_validation(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/validation-result")
def submit_validation_result(
    project_id: int,
    run_id: int,
    payload: ValidationResultRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.record_validation_result(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
            passed=payload.passed,
            tests=payload.tests,
            summary=payload.summary,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/publish")
def publish_pr(
    project_id: int,
    run_id: int,
    payload: PublishApprovalRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.approve_and_publish_pr(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
            approval_id=payload.approval_id,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/ci-status")
def check_ci(
    project_id: int,
    run_id: int,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.check_pr_ci_status(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
        )
    except Exception as exc:
        _handle_domain_error(exc)


@router.post("/api/projects/{project_id}/autonomous/runs/{run_id}/cancel")
def cancel_run(
    project_id: int,
    run_id: int,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    try:
        return ae.cancel_autonomous_run(
            db,
            user=current_user,
            project_id=project_id,
            run_id=run_id,
        )
    except Exception as exc:
        _handle_domain_error(exc)

