from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    AgentApproval,
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    ApprovalStatus,
    AuditLog,
    Milestone,
    Project,
    Task,
    TaskDependency,
    User,
)
from app.services.project_operations import (
    create_milestone,
    create_task,
    cycle_exists,
    get_project,
    get_project_membership,
    require_project_manager,
    require_project_member,
    update_milestone,
    update_task,
)

SUPPORTED_OPERATION_ACTIONS = frozenset(
    {
        "create_task",
        "update_task",
        "change_task_status",
        "change_task_priority",
        "assign_task",
        "create_milestone",
        "update_milestone",
        "add_dependency",
        "create_tasks_from_meeting_actions",
    }
)

_DEFAULT_EXPIRY_HOURS = 24


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _payload_digest(action_type: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps({"action_type": action_type, "payload": payload}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_proposal_payload(
    db: Session,
    *,
    project: Project,
    action_type: str,
    payload: dict[str, Any],
) -> None:
    if action_type not in SUPPORTED_OPERATION_ACTIONS:
        raise HTTPException(status_code=422, detail=f"Unsupported operation action_type: {action_type}")

    if action_type in {"create_task", "update_task", "assign_task"}:
        assignee_id = payload.get("assignee_id", payload.get("assigned_to"))
        if assignee_id is not None:
            if not _is_strict_int(assignee_id) or get_project_membership(db, project.id, assignee_id) is None:
                raise HTTPException(status_code=422, detail="Assignee must be a member of this project.")
        milestone_id = payload.get("milestone_id")
        if milestone_id is not None:
            if not _is_strict_int(milestone_id):
                raise HTTPException(status_code=422, detail="Invalid milestone_id.")
            ms = db.query(Milestone).filter_by(id=milestone_id, project_id=project.id).first()
            if ms is None:
                raise HTTPException(status_code=422, detail="Milestone does not belong to this project.")

    if action_type in {"update_task", "change_task_status", "change_task_priority", "assign_task"}:
        task_id = payload.get("task_id")
        if not _is_strict_int(task_id) or db.query(Task).filter_by(id=task_id, project_id=project.id).first() is None:
            raise HTTPException(status_code=404, detail="Target task not found in this project.")

    if action_type == "create_task" and not str(payload.get("title") or "").strip():
        raise HTTPException(status_code=422, detail="Task title is required.")

    if action_type == "create_milestone" and not str(payload.get("title") or "").strip():
        raise HTTPException(status_code=422, detail="Milestone title is required.")

    if action_type == "update_milestone":
        ms_id = payload.get("milestone_id")
        if not _is_strict_int(ms_id) or db.query(Milestone).filter_by(id=ms_id, project_id=project.id).first() is None:
            raise HTTPException(status_code=404, detail="Target milestone not found in this project.")

    if action_type == "add_dependency":
        task_id = payload.get("task_id")
        dep_id = payload.get("depends_on_task_id")
        if not _is_strict_int(task_id) or not _is_strict_int(dep_id):
            raise HTTPException(status_code=422, detail="Both task_id and depends_on_task_id are required.")
        if task_id == dep_id:
            raise HTTPException(status_code=422, detail="A task cannot depend on itself.")
        if db.query(Task).filter_by(id=task_id, project_id=project.id).first() is None:
            raise HTTPException(status_code=404, detail="Task not found in this project.")
        if db.query(Task).filter_by(id=dep_id, project_id=project.id).first() is None:
            raise HTTPException(status_code=404, detail="Dependency task not found in this project.")
        if cycle_exists(db, task_id, dep_id):
            raise HTTPException(status_code=409, detail="Adding this dependency would create a cycle.")

    if action_type == "create_tasks_from_meeting_actions":
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise HTTPException(status_code=422, detail="At least one meeting action item is required.")
        for item in items:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                raise HTTPException(status_code=422, detail="Each proposed task item requires a title.")
            item_assignee = item.get("assignee_id", item.get("assigned_to"))
            if item_assignee is not None:
                if not _is_strict_int(item_assignee) or get_project_membership(db, project.id, item_assignee) is None:
                    raise HTTPException(status_code=422, detail="Proposed task assignee must be a member of this project.")


def propose_project_operation(
    db: Session,
    *,
    project_id: int,
    user: User,
    action_type: str,
    action_payload: dict[str, Any],
    goal: str | None = None,
    idempotency_key: str | None = None,
    expires_in_hours: int = _DEFAULT_EXPIRY_HOURS,
) -> dict[str, Any]:
    """Create a validated, idempotent project operation proposal awaiting human approval."""
    project = get_project(db, project_id, user)
    require_project_member(db, project.id, user)

    if idempotency_key:
        existing_run = (
            db.query(AgentRun)
            .filter_by(organization_id=project.organization_id, idempotency_key=idempotency_key)
            .first()
        )
        if existing_run is not None:
            if existing_run.project_id != project.id:
                raise HTTPException(status_code=409, detail="Idempotency key belongs to another project.")
            existing_approval = (
                db.query(AgentApproval)
                .filter_by(agent_run_id=existing_run.id)
                .order_by(AgentApproval.id.desc())
                .first()
            )
            if existing_approval is not None:
                return _serialize_approval(existing_run, existing_approval)

    _validate_proposal_payload(db, project=project, action_type=action_type, payload=action_payload)

    now = _utc_now()
    digest = _payload_digest(action_type, action_payload)
    stored_payload = {**action_payload, "_proposal_digest": digest}

    run = AgentRun(
        organization_id=project.organization_id,
        project_id=project.id,
        requested_by=user.id,
        goal=(goal or f"Propose {action_type}").strip()[:500],
        status=AgentRunStatus.WAITING_FOR_APPROVAL,
        execution_plan={"action_type": action_type, "digest": digest},
        idempotency_key=idempotency_key,
        started_at=now,
    )
    db.add(run)
    db.flush()

    approval = AgentApproval(
        agent_run_id=run.id,
        requested_by=user.id,
        action_type=action_type,
        action_payload=stored_payload,
        status=ApprovalStatus.PENDING,
        expires_at=now + timedelta(hours=max(1, expires_in_hours)),
    )
    db.add(approval)
    db.flush()

    db.add(
        AgentEvent(
            agent_run_id=run.id,
            event_type="proposal_created",
            event_payload={"approval_id": approval.id, "action_type": action_type, "digest": digest},
            sequence_number=1,
        )
    )
    db.add(
        AuditLog(
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="agent.operation.proposed",
            resource_type="agent_approval",
            resource_id=str(approval.id),
            after_state={"action_type": action_type},
        )
    )
    db.commit()
    db.refresh(run)
    db.refresh(approval)
    return _serialize_approval(run, approval)


def _execute_approved_payload(
    db: Session,
    *,
    project: Project,
    user: User,
    action_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    clean = {k: v for k, v in payload.items() if k != "_proposal_digest"}
    if "assigned_to" in clean and "assignee_id" not in clean:
        clean["assignee_id"] = clean.pop("assigned_to")
    if action_type == "create_task":
        task = create_task(db, project, user, clean)
        status_val = task.status.value if hasattr(task.status, "value") else str(task.status)
        return {"created_task_id": task.id, "title": task.title, "status": status_val}
    if action_type in {"update_task", "change_task_status", "change_task_priority", "assign_task"}:
        task_id = int(clean["task_id"])
        task = db.query(Task).filter_by(id=task_id, project_id=project.id).first()
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found.")
        fields = {k: v for k, v in clean.items() if k != "task_id"}
        updated = update_task(db, task, user, fields)
        status_val = updated.status.value if hasattr(updated.status, "value") else str(updated.status)
        priority_val = updated.priority.value if hasattr(updated.priority, "value") else str(updated.priority)
        return {
            "task_id": updated.id,
            "title": updated.title,
            "status": status_val,
            "priority": priority_val,
            "assignee_id": updated.assignee_id,
        }
    if action_type == "create_milestone":
        ms = create_milestone(db, project, user, clean)
        ms_status = ms.status.value if hasattr(ms.status, "value") else str(ms.status)
        return {"created_milestone_id": ms.id, "title": ms.title, "status": ms_status}
    if action_type == "update_milestone":
        ms_id = int(clean["milestone_id"])
        ms = db.query(Milestone).filter_by(id=ms_id, project_id=project.id).first()
        if ms is None:
            raise HTTPException(status_code=404, detail="Milestone not found.")
        fields = {k: v for k, v in clean.items() if k != "milestone_id"}
        updated = update_milestone(db, ms, user, fields)
        ms_status = updated.status.value if hasattr(updated.status, "value") else str(updated.status)
        return {"milestone_id": updated.id, "title": updated.title, "status": ms_status}
    if action_type == "add_dependency":
        task_id = int(clean["task_id"])
        dep_id = int(clean["depends_on_task_id"])
        if cycle_exists(db, task_id, dep_id):
            raise HTTPException(status_code=409, detail="Dependency cycle detected.")
        existing = db.query(TaskDependency).filter_by(task_id=task_id, depends_on_task_id=dep_id).first()
        if existing is None:
            dep = TaskDependency(project_id=project.id, task_id=task_id, depends_on_task_id=dep_id)
            db.add(dep)
            db.flush()
            dep_pk = dep.id
        else:
            dep_pk = existing.id
        return {"dependency_id": dep_pk, "task_id": task_id, "depends_on_task_id": dep_id}
    if action_type == "create_tasks_from_meeting_actions":
        created_ids: list[int] = []
        for item in clean.get("items", []):
            task = create_task(db, project, user, dict(item))
            created_ids.append(task.id)
        return {"created_task_ids": created_ids, "count": len(created_ids)}
    raise HTTPException(status_code=422, detail=f"Unsupported action_type: {action_type}")


def decide_project_operation(
    db: Session,
    *,
    project_id: int,
    approval_id: int,
    user: User,
    approve: bool,
    decision_note: str | None = None,
) -> dict[str, Any]:
    """Approve (and deterministically execute once) or reject an operation proposal."""
    project = get_project(db, project_id, user)
    require_project_manager(db, project.id, user)

    approval = db.get(AgentApproval, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Operation proposal not found.")
    run = db.get(AgentRun, approval.agent_run_id)
    if run is None or run.project_id != project.id or run.organization_id != project.organization_id:
        raise HTTPException(status_code=404, detail="Operation proposal not found.")

    if approval.status != ApprovalStatus.PENDING:
        raise HTTPException(
            status_code=409,
            detail=f"Proposal has already been {approval.status.value}.",
        )

    now = _utc_now()
    expires_at = _as_utc(approval.expires_at)
    if expires_at is not None and expires_at < now:
        approval.status = ApprovalStatus.EXPIRED
        approval.decided_at = now
        approval.approver_id = user.id
        approval.decision_note = "Expired before decision."
        run.status = AgentRunStatus.CANCELLED
        run.completed_at = now
        db.add(
            AgentEvent(
                agent_run_id=run.id,
                event_type="proposal_expired",
                event_payload={"approval_id": approval.id},
                sequence_number=2,
            )
        )
        db.commit()
        raise HTTPException(status_code=409, detail="Operation proposal has expired.")

    if not approve:
        approval.status = ApprovalStatus.REJECTED
        approval.approver_id = user.id
        approval.decided_at = now
        approval.decision_note = decision_note
        run.status = AgentRunStatus.CANCELLED
        run.completed_at = now
        db.add(
            AgentEvent(
                agent_run_id=run.id,
                event_type="proposal_rejected",
                event_payload={"approval_id": approval.id, "rejected_by": user.id},
                sequence_number=2,
            )
        )
        db.add(
            AuditLog(
                organization_id=project.organization_id,
                project_id=project.id,
                actor_id=user.id,
                action="agent.operation.rejected",
                resource_type="agent_approval",
                resource_id=str(approval.id),
                after_state={"action_type": approval.action_type},
            )
        )
        db.commit()
        db.refresh(run)
        db.refresh(approval)
        return _serialize_approval(run, approval)

    # Verify payload digest is present and matches the original proposal, and
    # re-validate project invariants at execution time.
    stored_payload = dict(approval.action_payload or {})
    expected_digest = stored_payload.get("_proposal_digest")
    clean_payload = {k: v for k, v in stored_payload.items() if k != "_proposal_digest"}
    if (
        not isinstance(expected_digest, str)
        or not expected_digest
        or _payload_digest(approval.action_type, clean_payload) != expected_digest
    ):
        raise HTTPException(status_code=409, detail="Proposal payload integrity check failed.")

    _validate_proposal_payload(
        db,
        project=project,
        action_type=approval.action_type,
        payload=clean_payload,
    )

    try:
        outcome = _execute_approved_payload(
            db,
            project=project,
            user=user,
            action_type=approval.action_type,
            payload=stored_payload,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        run_retry = db.get(AgentRun, run.id)
        if run_retry is not None:
            run_retry.status = AgentRunStatus.FAILED
            run_retry.error_summary = str(exc)[:500]
            run_retry.completed_at = _utc_now()
            db.commit()
        raise HTTPException(status_code=500, detail="Operation execution failed.") from None

    approval.status = ApprovalStatus.APPROVED
    approval.approver_id = user.id
    approval.decided_at = now
    approval.decision_note = decision_note
    run.status = AgentRunStatus.COMPLETED
    run.result = {"verified": True, "outcome": outcome}
    run.completed_at = now

    db.add(
        AgentEvent(
            agent_run_id=run.id,
            event_type="proposal_executed",
            event_payload={"approval_id": approval.id, "outcome": outcome, "approved_by": user.id},
            sequence_number=2,
        )
    )
    db.add(
        AuditLog(
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="agent.operation.executed",
            resource_type="agent_approval",
            resource_id=str(approval.id),
            after_state={"action_type": approval.action_type, "outcome": outcome},
        )
    )
    db.commit()
    db.refresh(run)
    db.refresh(approval)
    return _serialize_approval(run, approval)


def list_project_operations(db: Session, *, project_id: int, user: User) -> list[dict[str, Any]]:
    project = get_project(db, project_id, user)
    require_project_member(db, project.id, user)
    rows = (
        db.query(AgentApproval, AgentRun)
        .join(AgentRun, AgentRun.id == AgentApproval.agent_run_id)
        .filter(
            AgentRun.project_id == project.id,
            AgentRun.organization_id == project.organization_id,
        )
        .order_by(AgentApproval.requested_at.desc(), AgentApproval.id.desc())
        .limit(50)
        .all()
    )
    return [_serialize_approval(run, approval) for approval, run in rows]


def _serialize_approval(run: AgentRun, approval: AgentApproval) -> dict[str, Any]:
    clean_payload = {k: v for k, v in (approval.action_payload or {}).items() if k != "_proposal_digest"}
    return {
        "approval_id": approval.id,
        "agent_run_id": run.id,
        "project_id": run.project_id,
        "goal": run.goal,
        "action_type": approval.action_type,
        "action_payload": clean_payload,
        "status": approval.status.value,
        "run_status": run.status.value,
        "requested_by": approval.requested_by,
        "approver_id": approval.approver_id,
        "decision_note": approval.decision_note,
        "requested_at": approval.requested_at.isoformat() if approval.requested_at else None,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
        "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
        "result": run.result,
        "error_summary": run.error_summary,
    }

