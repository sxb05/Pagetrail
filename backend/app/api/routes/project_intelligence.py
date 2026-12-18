from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.schemas.project_intelligence import (
    MeetingItemReviewRequest,
    OperationDecisionRequest,
    OperationProposalRequest,
    ProjectDecisionConfirmRequest,
    WorkProfileUpdateRequest,
)
from app.services.external_integrations import list_external_integration_providers
from app.services.project_intelligence import (
    build_personal_workspace,
    build_project_understanding,
    build_user_work_profile,
    confirm_project_decision,
    extract_meeting_intelligence,
    generate_personal_report,
    generate_project_report,
    reconcile_project_tasks,
    review_meeting_item,
    update_user_work_profile,
)
from app.services.project_ops_approval import (
    decide_project_operation,
    list_project_operations,
    propose_project_operation,
)

router = APIRouter(tags=["project-intelligence"])


@router.get("/api/projects/{project_id}/intelligence/understanding")
def get_project_understanding_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return build_project_understanding(db, project_id, current_user)


@router.post("/api/projects/{project_id}/intelligence/understanding/confirm")
def confirm_project_decision_route(
    project_id: int,
    payload: ProjectDecisionConfirmRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return confirm_project_decision(
        db,
        project_id,
        current_user,
        category=payload.category,
        statement=payload.statement,
        evidence_ref=payload.evidence_ref,
    )


@router.get("/api/projects/{project_id}/intelligence/work-profile")
def get_work_profile_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return build_user_work_profile(db, project_id, current_user)


@router.patch("/api/projects/{project_id}/intelligence/work-profile")
def update_work_profile_route(
    project_id: int,
    payload: WorkProfileUpdateRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return update_user_work_profile(
        db,
        project_id,
        current_user,
        responsibilities=payload.responsibilities,
        github_handle=payload.github_handle,
    )


@router.get("/api/projects/{project_id}/intelligence/personal-workspace")
def get_personal_workspace_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return build_personal_workspace(db, project_id, current_user)


@router.get("/api/projects/{project_id}/intelligence/meetings")
def get_meeting_intelligence_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return extract_meeting_intelligence(db, project_id, current_user)


@router.post("/api/projects/{project_id}/intelligence/meetings/{note_id}/items/{item_id}/review")
def review_meeting_item_route(
    project_id: int,
    note_id: int,
    item_id: str,
    payload: MeetingItemReviewRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return review_meeting_item(
        db,
        project_id,
        note_id,
        item_id,
        current_user,
        review_status=payload.review_status,
    )


@router.get("/api/projects/{project_id}/intelligence/reconciliation")
def get_task_reconciliation_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return reconcile_project_tasks(db, project_id, current_user)


@router.get("/api/projects/{project_id}/intelligence/reports/project")
def get_project_report_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return generate_project_report(db, project_id, current_user)


@router.get("/api/projects/{project_id}/intelligence/reports/personal")
def get_personal_report_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return generate_personal_report(db, project_id, current_user)


@router.get("/api/projects/{project_id}/operations")
def list_operations_route(
    project_id: int,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return {"items": list_project_operations(db, project_id=project_id, user=current_user)}


@router.post("/api/projects/{project_id}/operations/propose")
def propose_operation_route(
    project_id: int,
    payload: OperationProposalRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return propose_project_operation(
        db,
        project_id=project_id,
        user=current_user,
        action_type=payload.action_type,
        action_payload=payload.action_payload,
        goal=payload.goal,
        idempotency_key=payload.idempotency_key,
        expires_in_hours=payload.expires_in_hours,
    )


@router.post("/api/projects/{project_id}/operations/{approval_id}/decide")
def decide_operation_route(
    project_id: int,
    approval_id: int,
    payload: OperationDecisionRequest,
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return decide_project_operation(
        db,
        project_id=project_id,
        approval_id=approval_id,
        user=current_user,
        approve=payload.approve,
        decision_note=payload.decision_note,
    )


@router.get("/api/integrations/providers")
def list_integration_providers_route(
    current_user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
):
    return {"providers": list_external_integration_providers(db, current_user)}

