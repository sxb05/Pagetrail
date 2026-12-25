from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.routes.auth import CurrentUser, get_db
from app.db.models import OrganizationMember
from app.services.evaluation_framework import load_evaluation_history, run_evaluation_suite
from app.services.project_operations import ensure_personal_organization

router = APIRouter(tags=["evaluations"])


def _require_eval_admin(db: Session, current_user: CurrentUser) -> int:
    org = ensure_personal_organization(db, current_user)
    member = (
        db.query(OrganizationMember)
        .filter(
            OrganizationMember.organization_id == org.id,
            OrganizationMember.user_id == current_user.id,
        )
        .first()
    )
    role = getattr(member.role, "value", getattr(member, "role", "")) if member else ""
    if str(role).lower() not in {"owner", "admin", "manager"}:
        raise HTTPException(
            status_code=403,
            detail="Administrator authorization is required to access evaluations.",
        )
    return org.id


@router.get("/api/evaluations/history")
def get_evaluations_history(
    current_user: CurrentUser,
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=50),
):
    org_id = _require_eval_admin(db, current_user)
    items = load_evaluation_history(limit=limit, db=db, organization_id=org_id)
    return {"items": items, "latest": items[-1] if items else None}


@router.post("/api/evaluations/run")
def trigger_evaluation_run(
    current_user: CurrentUser,
    db: Session = Depends(get_db),
):
    org_id = _require_eval_admin(db, current_user)
    return run_evaluation_suite(
        persist=True,
        db=db,
        organization_id=org_id,
        user_id=current_user.id,
    )

