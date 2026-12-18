from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    AgentArtifact,
    AgentRun,
    AgentRunStatus,
    AuditLog,
    GitHubCommit,
    GitHubIssue,
    GitHubPullRequest,
    GitHubRepositorySyncState,
    IntegrationRepository,
    MeetingNote,
    Milestone,
    Project,
    ProjectDocument,
    ProjectMember,
    Task,
    TaskDependency,
    TaskPriority,
    TaskStatus,
    User,
)
from app.services.project_operations import (
    get_project,
    require_project_manager,
    require_project_member,
)

_STALE_HOURS = 48
_SCAN_GOAL_PREFIX = "Repository intelligence scan"
_DECISION_ARTIFACT_TYPE = "project_decision"
_WORK_PROFILE_ARTIFACT_TYPE = "user_work_profile_override"
_MEETING_REVIEW_ARTIFACT_TYPE = "meeting_item_review"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    normalized = _as_utc(dt)
    return normalized.isoformat() if normalized is not None else None


def _is_stale(dt: datetime | None, now: datetime) -> bool:
    normalized = _as_utc(dt)
    if normalized is None:
        return True
    return (now - normalized) > timedelta(hours=_STALE_HOURS)


def _ensure_system_run(db: Session, project: Project, user: User, goal: str) -> AgentRun:
    run = AgentRun(
        organization_id=project.organization_id,
        project_id=project.id,
        requested_by=user.id,
        goal=goal,
        status=AgentRunStatus.COMPLETED,
        started_at=_utc_now(),
        completed_at=_utc_now(),
    )
    db.add(run)
    db.flush()
    return run


def _read_artifact_records(
    db: Session,
    *,
    project_id: int,
    artifact_type: str,
    created_by: int | None = None,
) -> list[dict[str, Any]]:
    query = db.query(AgentArtifact).filter(
        AgentArtifact.project_id == project_id,
        AgentArtifact.artifact_type == artifact_type,
    )
    if created_by is not None:
        query = query.filter(AgentArtifact.created_by == created_by)
    rows = query.order_by(AgentArtifact.created_at.desc(), AgentArtifact.id.desc()).all()
    records: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row.storage_path)
            if isinstance(payload, dict):
                payload.setdefault("id", row.id)
                payload.setdefault("created_at", _iso(row.created_at))
                payload.setdefault("created_by", row.created_by)
                records.append(payload)
        except Exception:
            continue
    return records


def _load_project_records(db: Session, project_id: int) -> dict[str, Any]:
    tasks = (
        db.query(Task)
        .filter(Task.project_id == project_id)
        .order_by(Task.updated_at.desc(), Task.id.desc())
        .all()
    )
    milestones = (
        db.query(Milestone)
        .filter(Milestone.project_id == project_id)
        .order_by(Milestone.due_date.asc().nulls_last(), Milestone.id.asc())
        .all()
    )
    task_ids = [t.id for t in tasks]
    dependencies = (
        db.query(TaskDependency)
        .filter(TaskDependency.task_id.in_(task_ids))
        .all()
        if task_ids
        else []
    )
    documents = (
        db.query(ProjectDocument)
        .filter(ProjectDocument.project_id == project_id)
        .order_by(ProjectDocument.updated_at.desc(), ProjectDocument.id.desc())
        .all()
    )
    meeting_notes = (
        db.query(MeetingNote)
        .filter(MeetingNote.project_id == project_id)
        .order_by(MeetingNote.meeting_date.desc(), MeetingNote.id.desc())
        .all()
    )
    members = (
        db.query(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .filter(ProjectMember.project_id == project_id)
        .all()
    )
    repositories = (
        db.query(IntegrationRepository)
        .filter(IntegrationRepository.project_id == project_id, IntegrationRepository.is_active.is_(True))
        .order_by(IntegrationRepository.id.asc())
        .all()
    )
    repo_ids = [r.id for r in repositories]
    sync_states = (
        db.query(GitHubRepositorySyncState)
        .filter(GitHubRepositorySyncState.integration_repository_id.in_(repo_ids))
        .all()
        if repo_ids
        else []
    )
    sync_state_ids = [s.id for s in sync_states]
    issues = (
        db.query(GitHubIssue)
        .filter(GitHubIssue.sync_state_id.in_(sync_state_ids))
        .order_by(GitHubIssue.updated_at_github.desc().nulls_last(), GitHubIssue.id.desc())
        .limit(50)
        .all()
        if sync_state_ids
        else []
    )
    pull_requests = (
        db.query(GitHubPullRequest)
        .filter(GitHubPullRequest.sync_state_id.in_(sync_state_ids))
        .order_by(GitHubPullRequest.updated_at_github.desc().nulls_last(), GitHubPullRequest.id.desc())
        .limit(50)
        .all()
        if sync_state_ids
        else []
    )
    commits = (
        db.query(GitHubCommit)
        .filter(GitHubCommit.sync_state_id.in_(sync_state_ids))
        .order_by(GitHubCommit.committed_at.desc().nulls_last(), GitHubCommit.id.desc())
        .limit(30)
        .all()
        if sync_state_ids
        else []
    )
    latest_scan = (
        db.query(AgentRun)
        .filter(
            AgentRun.project_id == project_id,
            AgentRun.goal.like(f"{_SCAN_GOAL_PREFIX}%"),
            AgentRun.status == AgentRunStatus.COMPLETED,
        )
        .order_by(AgentRun.completed_at.desc().nulls_last(), AgentRun.id.desc())
        .first()
    )
    return {
        "tasks": tasks,
        "milestones": milestones,
        "dependencies": dependencies,
        "documents": documents,
        "meeting_notes": meeting_notes,
        "members": members,
        "repositories": repositories,
        "sync_states": sync_states,
        "issues": issues,
        "pull_requests": pull_requests,
        "commits": commits,
        "latest_scan": latest_scan,
    }


def _detect_stack(repositories: list[IntegrationRepository], documents: list[ProjectDocument], scan_result: dict[str, Any] | None) -> list[str]:
    detected: list[str] = []
    text_blobs: list[str] = [d.filename.lower() for d in documents]
    if isinstance(scan_result, dict):
        text_blobs.append(json.dumps(scan_result).lower())
    for repo in repositories:
        text_blobs.append(repo.repository_full_name.lower())
    combined = " ".join(text_blobs)
    checks = [
        ("Python / FastAPI", ("fastapi", "pyproject.toml", "requirements.txt", "alembic")),
        ("React / TypeScript", ("package.json", "tsconfig", "vite", "react")),
        ("PostgreSQL / pgvector", ("postgres", "pgvector", "sqlalchemy", "alembic")),
        ("LangGraph / LangChain", ("langgraph", "langchain")),
    ]
    for label, tokens in checks:
        if any(tok in combined for tok in tokens):
            detected.append(label)
    return detected


def build_project_understanding(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.1: Derive structured project understanding with provenance & freshness."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    now = _utc_now()
    records = _load_project_records(db, project.id)

    tasks: list[Task] = records["tasks"]
    milestones: list[Milestone] = records["milestones"]
    dependencies: list[TaskDependency] = records["dependencies"]
    documents: list[ProjectDocument] = records["documents"]
    meeting_notes: list[MeetingNote] = records["meeting_notes"]
    repositories: list[IntegrationRepository] = records["repositories"]
    sync_states: list[GitHubRepositorySyncState] = records["sync_states"]
    issues: list[GitHubIssue] = records["issues"]
    pull_requests: list[GitHubPullRequest] = records["pull_requests"]
    commits: list[GitHubCommit] = records["commits"]
    latest_scan: AgentRun | None = records["latest_scan"]

    scan_result = latest_scan.result if latest_scan and isinstance(latest_scan.result, dict) else None
    stack = _detect_stack(repositories, documents, scan_result)

    active_tasks = [t for t in tasks if t.status in {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED}]
    completed_tasks = [t for t in tasks if t.status == TaskStatus.DONE]
    blocked_tasks = [t for t in tasks if t.status == TaskStatus.BLOCKED]
    overdue_tasks = [
        t for t in active_tasks
        if t.due_date is not None and _as_utc(t.due_date) is not None and _as_utc(t.due_date) < now  # type: ignore[operator]
    ]
    open_issues = [i for i in issues if str(i.state).lower() == "open"]
    open_prs = [pr for pr in pull_requests if str(pr.state).lower() == "open"]

    provenance: list[dict[str, Any]] = []
    stale_sources: list[str] = []

    for repo in repositories:
        sync = next((s for s in sync_states if s.integration_repository_id == repo.id), None)
        last_sync = sync.last_successful_sync_at if sync else None
        stale = _is_stale(last_sync, now)
        if stale:
            stale_sources.append(f"GitHub sync ({repo.repository_full_name})")
        provenance.append(
            {
                "source_type": "github_repository",
                "source_id": str(repo.id),
                "label": repo.repository_full_name,
                "updated_at": _iso(last_sync or repo.updated_at),
                "commit_sha": commits[0].sha if commits else None,
                "stale": stale,
            }
        )
    for doc in documents[:10]:
        provenance.append(
            {
                "source_type": "project_document",
                "source_id": str(doc.id),
                "label": doc.filename,
                "updated_at": _iso(doc.updated_at),
                "commit_sha": None,
                "stale": False,
            }
        )
    for note in meeting_notes[:5]:
        provenance.append(
            {
                "source_type": "meeting_note",
                "source_id": str(note.id),
                "label": note.title,
                "updated_at": _iso(note.updated_at),
                "commit_sha": None,
                "stale": False,
            }
        )
    if latest_scan is not None:
        scan_stale = _is_stale(latest_scan.completed_at, now)
        if scan_stale:
            stale_sources.append("Repository intelligence scan")
        provenance.append(
            {
                "source_type": "repository_scan",
                "source_id": str(latest_scan.id),
                "label": latest_scan.goal,
                "updated_at": _iso(latest_scan.completed_at),
                "commit_sha": None,
                "stale": scan_stale,
            }
        )

    confirmed_decisions = _read_artifact_records(
        db,
        project_id=project.id,
        artifact_type=_DECISION_ARTIFACT_TYPE,
    )

    risks: list[dict[str, str]] = []
    if blocked_tasks:
        risks.append({"category": "verified", "summary": f"{len(blocked_tasks)} task(s) are currently marked blocked."})
    if overdue_tasks:
        risks.append({"category": "verified", "summary": f"{len(overdue_tasks)} active task(s) are past their due date."})
    if not repositories:
        risks.append({"category": "observation", "summary": "No GitHub repository is linked to this project."})
    elif stale_sources:
        risks.append({"category": "observation", "summary": f"Stale sources detected: {', '.join(stale_sources)}."})

    purpose = (
        project.description.strip()
        if project.description and project.description.strip()
        else (
            f"Derived from {len(repositories)} linked repository(s), {len(documents)} project document(s), "
            f"and {len(tasks)} tracked task(s)."
        )
    )

    return {
        "project_id": project.id,
        "project_name": project.name,
        "status": project.status.value,
        "generated_at": _iso(now),
        "evidence": {
            "task_count": len(tasks),
            "active_task_count": len(active_tasks),
            "completed_task_count": len(completed_tasks),
            "blocked_task_count": len(blocked_tasks),
            "overdue_task_count": len(overdue_tasks),
            "milestone_count": len(milestones),
            "dependency_count": len(dependencies),
            "document_count": len(documents),
            "meeting_note_count": len(meeting_notes),
            "repository_count": len(repositories),
            "open_issue_count": len(open_issues),
            "open_pr_count": len(open_prs),
            "recent_commit_count": len(commits),
        },
        "derived": {
            "purpose": purpose,
            "technology_stack": stack,
            "repositories": [
                {
                    "id": r.id,
                    "full_name": r.repository_full_name,
                    "default_branch": r.default_branch,
                }
                for r in repositories
            ],
            "active_tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "status": t.status.value,
                    "priority": t.priority.value,
                    "due_date": _iso(t.due_date),
                }
                for t in active_tasks[:15]
            ],
            "recent_commits": [
                {
                    "sha": c.sha,
                    "message": (c.message or "").splitlines()[0][:120],
                    "author": c.author_name,
                    "committed_at": _iso(c.committed_at),
                }
                for c in commits[:10]
            ],
            "open_issues": [
                {"number": i.issue_number, "title": i.title, "url": i.html_url}
                for i in open_issues[:10]
            ],
            "open_pull_requests": [
                {"number": pr.pr_number, "title": pr.title, "url": pr.html_url}
                for pr in open_prs[:10]
            ],
            "risks_and_blockers": risks,
        },
        "confirmed_decisions": confirmed_decisions,
        "freshness": {
            "is_stale": bool(stale_sources),
            "stale_sources": stale_sources,
            "stale_threshold_hours": _STALE_HOURS,
        },
        "provenance": provenance,
    }


def confirm_project_decision(
    db: Session,
    project_id: int,
    user: User,
    *,
    category: str,
    statement: str,
    evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Persist an authorized user's confirmed decision or correction separately from raw evidence."""
    project = get_project(db, project_id, user)
    require_project_manager(db, project_id, user)
    cleaned = statement.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="Confirmation statement cannot be empty.")

    run = _ensure_system_run(db, project, user, "Confirmed project decision")
    payload = {
        "category": category.strip() or "decision",
        "statement": cleaned,
        "evidence_ref": evidence_ref.strip() if evidence_ref else None,
        "confirmed_by": user.username,
        "confirmed_by_user_id": user.id,
        "confirmed_at": _iso(_utc_now()),
    }
    artifact = AgentArtifact(
        agent_run_id=run.id,
        project_id=project.id,
        created_by=user.id,
        name=f"decision-{run.id}",
        artifact_type=_DECISION_ARTIFACT_TYPE,
        storage_path=json.dumps(payload, ensure_ascii=False),
        mime_type="application/json",
    )
    db.add(artifact)
    db.add(
        AuditLog(
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="project.decision.confirm",
            resource_type="project",
            resource_id=str(project.id),
            after_state={"category": payload["category"]},
        )
    )
    db.commit()
    db.refresh(artifact)
    payload["id"] = artifact.id
    return payload


def build_user_work_profile(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.2: Derive user's project role & responsibilities from authoritative records."""
    project = get_project(db, project_id, user)
    membership = require_project_member(db, project_id, user)
    now = _utc_now()
    records = _load_project_records(db, project.id)

    tasks: list[Task] = records["tasks"]
    dependencies: list[TaskDependency] = records["dependencies"]
    issues: list[GitHubIssue] = records["issues"]
    pull_requests: list[GitHubPullRequest] = records["pull_requests"]

    overrides = _read_artifact_records(
        db,
        project_id=project.id,
        artifact_type=_WORK_PROFILE_ARTIFACT_TYPE,
        created_by=user.id,
    )
    latest_override = overrides[0] if overrides else None
    github_handle = (
        str(latest_override.get("github_handle") or "").strip().lower()
        if latest_override
        else user.username.lower()
    )
    confirmed_responsibilities = (
        list(latest_override.get("responsibilities") or [])
        if latest_override
        else []
    )

    my_tasks = [t for t in tasks if t.assignee_id == user.id]
    active_tasks = [t for t in my_tasks if t.status in {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED}]
    blocked_tasks = [t for t in my_tasks if t.status == TaskStatus.BLOCKED]
    upcoming_deadlines = sorted(
        [t for t in active_tasks if t.due_date is not None],
        key=lambda item: _as_utc(item.due_date) or now,
    )

    my_task_ids = {t.id for t in my_tasks}
    task_map = {t.id: t for t in tasks}
    relevant_deps = [
        {
            "task_id": d.task_id,
            "task_title": task_map[d.task_id].title if d.task_id in task_map else f"Task #{d.task_id}",
            "depends_on_task_id": d.depends_on_task_id,
            "depends_on_title": task_map[d.depends_on_task_id].title if d.depends_on_task_id in task_map else f"Task #{d.depends_on_task_id}",
            "depends_on_status": task_map[d.depends_on_task_id].status.value if d.depends_on_task_id in task_map else None,
        }
        for d in dependencies
        if d.task_id in my_task_ids or d.depends_on_task_id in my_task_ids
    ]

    relevant_issues = [
        {"number": i.issue_number, "title": i.title, "state": i.state, "url": i.html_url}
        for i in issues
        if (i.author_login and i.author_login.lower() == github_handle)
        or any(str(a).lower() == github_handle for a in (i.assignees or []))
    ]
    relevant_prs = [
        {"number": pr.pr_number, "title": pr.title, "state": pr.state, "url": pr.html_url}
        for pr in pull_requests
        if (pr.author_login and pr.author_login.lower() == github_handle)
        or any(str(a).lower() == github_handle for a in (pr.assignees or []))
    ]

    return {
        "project_id": project.id,
        "user_id": user.id,
        "username": user.username,
        "project_role": membership.role.value,
        "confirmed_responsibilities": confirmed_responsibilities,
        "github_handle": github_handle,
        "active_tasks": [
            {
                "id": t.id,
                "title": t.title,
                "status": t.status.value,
                "priority": t.priority.value,
                "due_date": _iso(t.due_date),
            }
            for t in active_tasks
        ],
        "blocked_tasks": [
            {"id": t.id, "title": t.title, "priority": t.priority.value}
            for t in blocked_tasks
        ],
        "upcoming_deadlines": [
            {"id": t.id, "title": t.title, "due_date": _iso(t.due_date), "priority": t.priority.value}
            for t in upcoming_deadlines[:10]
        ],
        "relevant_dependencies": relevant_deps,
        "relevant_issues": relevant_issues,
        "relevant_pull_requests": relevant_prs,
        "pending_actions": [
            f"Unblock task #{t.id}: {t.title}" for t in blocked_tasks
        ],
    }


def update_user_work_profile(
    db: Session,
    project_id: int,
    user: User,
    *,
    responsibilities: list[str],
    github_handle: str | None = None,
) -> dict[str, Any]:
    """Allow an authorized user to confirm/correct their own project work profile."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    cleaned_resp = [item.strip() for item in responsibilities if item and item.strip()]
    run = _ensure_system_run(db, project, user, "Update user work profile")
    payload = {
        "responsibilities": cleaned_resp,
        "github_handle": github_handle.strip() if github_handle else user.username,
        "updated_at": _iso(_utc_now()),
    }
    db.add(
        AgentArtifact(
            agent_run_id=run.id,
            project_id=project.id,
            created_by=user.id,
            name=f"work-profile-{user.id}",
            artifact_type=_WORK_PROFILE_ARTIFACT_TYPE,
            storage_path=json.dumps(payload, ensure_ascii=False),
            mime_type="application/json",
        )
    )
    db.commit()
    return build_user_work_profile(db, project.id, user)


def build_personal_workspace(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.3: Generate dynamic personal engineering brief & checklist."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    now = _utc_now()
    records = _load_project_records(db, project.id)
    profile = build_user_work_profile(db, project.id, user)

    tasks: list[Task] = records["tasks"]
    dependencies: list[TaskDependency] = records["dependencies"]
    task_map = {t.id: t for t in tasks}
    my_tasks = [t for t in tasks if t.assignee_id == user.id]

    def _entry(t: Task) -> dict[str, Any]:
        return {
            "source_type": "task",
            "source_id": t.id,
            "project_id": project.id,
            "title": t.title,
            "status": t.status.value,
            "priority": t.priority.value,
            "due_date": _iso(t.due_date),
            "assignee_id": t.assignee_id,
            "updated_at": _iso(t.updated_at),
            "evidence_ref": f"task:{t.id}",
        }

    active = [_entry(t) for t in my_tasks if t.status in {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED}]
    high_priority = [_entry(t) for t in my_tasks if t.status != TaskStatus.DONE and t.priority in {TaskPriority.HIGH, TaskPriority.URGENT}]
    overdue = [
        _entry(t)
        for t in my_tasks
        if t.status != TaskStatus.DONE and t.due_date is not None and _as_utc(t.due_date) is not None and _as_utc(t.due_date) < now  # type: ignore[operator]
    ]
    blocked = [_entry(t) for t in my_tasks if t.status == TaskStatus.BLOCKED]
    upcoming = sorted(
        [_entry(t) for t in my_tasks if t.status != TaskStatus.DONE and t.due_date is not None and (_as_utc(t.due_date) or now) >= now],
        key=lambda item: item["due_date"] or "",
    )
    recently_completed = [_entry(t) for t in my_tasks if t.status == TaskStatus.DONE][:10]

    my_task_ids = {t.id for t in my_tasks}
    blocking_dependencies = [
        {
            "task_id": d.task_id,
            "task_title": task_map[d.task_id].title if d.task_id in task_map else f"Task #{d.task_id}",
            "depends_on_task_id": d.depends_on_task_id,
            "depends_on_title": task_map[d.depends_on_task_id].title if d.depends_on_task_id in task_map else f"Task #{d.depends_on_task_id}",
            "depends_on_status": task_map[d.depends_on_task_id].status.value if d.depends_on_task_id in task_map else "unknown",
        }
        for d in dependencies
        if d.task_id in my_task_ids and d.depends_on_task_id in task_map and task_map[d.depends_on_task_id].status != TaskStatus.DONE
    ]

    suggestions: list[dict[str, str]] = []
    if overdue:
        suggestions.append({"kind": "recommendation", "text": f"Review {len(overdue)} overdue task(s) first: {overdue[0]['title']}."})
    if blocked:
        suggestions.append({"kind": "recommendation", "text": f"Resolve blocker on '{blocked[0]['title']}'."})
    if blocking_dependencies:
        suggestions.append({"kind": "recommendation", "text": f"Follow up on prerequisite '{blocking_dependencies[0]['depends_on_title']}'."})
    if not active and not suggestions:
        suggestions.append({"kind": "recommendation", "text": "No active assigned tasks. Review unassigned project tasks or open issues."})

    return {
        "project_id": project.id,
        "generated_at": _iso(now),
        "project_role": profile["project_role"],
        "active_tasks": active,
        "high_priority_tasks": high_priority,
        "overdue_tasks": overdue,
        "blocked_tasks": blocked,
        "upcoming_deadlines": upcoming,
        "recently_completed": recently_completed,
        "relevant_issues": profile["relevant_issues"],
        "relevant_pull_requests": profile["relevant_pull_requests"],
        "blocking_dependencies": blocking_dependencies,
        "suggested_next_actions": suggestions,
    }


def _stable_item_id(note_id: int, category: str, text: str) -> str:
    digest = hashlib.sha256(f"{note_id}:{category}:{text}".encode("utf-8")).hexdigest()[:12]
    return f"{note_id}-{category}-{digest}"


def _extract_items_from_note(note: MeetingNote, reviews: dict[str, str]) -> list[dict[str, Any]]:
    now_iso = _iso(_utc_now())
    text = f"{note.raw_content}\n{note.summary or ''}"
    extracted: list[dict[str, Any]] = []

    patterns = [
        ("decision", re.compile(r"^(?:decision|decided|agreed)\s*[:\-]\s*(.+)$", re.IGNORECASE), "high"),
        ("action_item", re.compile(r"^(?:action(?:\s*item)?|todo|task|[-*]\s*\[\s*\])\s*[:\-]?\s*(.+)$", re.IGNORECASE), "medium"),
        ("blocker", re.compile(r"^(?:blocker|blocked(?:\s+by)?)\s*[:\-]\s*(.+)$", re.IGNORECASE), "high"),
        ("risk", re.compile(r"^(?:risk|concern)\s*[:\-]\s*(.+)$", re.IGNORECASE), "medium"),
        ("dependency", re.compile(r"^(?:dependency|depends\s+on|waiting\s+on)\s*[:\-]\s*(.+)$", re.IGNORECASE), "medium"),
        ("unresolved_question", re.compile(r"^(?:question|open\s+question|unresolved)\s*[:\-]\s*(.+)$", re.IGNORECASE), "low"),
    ]

    owner_re = re.compile(r"(?:@([A-Za-z0-9_.-]+)|owner\s*[:=]\s*([A-Za-z0-9_.-]+))", re.IGNORECASE)
    date_re = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matched_cat = None
        content = line
        confidence = "medium"
        for cat, pat, conf in patterns:
            m = pat.match(line)
            if m:
                matched_cat = cat
                content = m.group(1).strip()
                confidence = conf
                break
        if matched_cat is None and line.endswith("?"):
            matched_cat = "unresolved_question"
            confidence = "low"
        if matched_cat is None:
            continue

        owner_match = owner_re.search(content)
        potential_owner = (owner_match.group(1) or owner_match.group(2)) if owner_match else None
        date_match = date_re.search(content)
        explicit_deadline = date_match.group(1) if date_match else None
        item_id = _stable_item_id(note.id, matched_cat, content)

        extracted.append(
            {
                "item_id": item_id,
                "meeting_note_id": note.id,
                "project_id": note.project_id,
                "category": matched_cat,
                "text": content,
                "potential_owner": potential_owner,
                "explicit_deadline": explicit_deadline,
                "source_excerpt": line[:240],
                "extracted_at": now_iso,
                "confidence": confidence,
                "review_status": reviews.get(item_id, "candidate"),
            }
        )
    return extracted


def extract_meeting_intelligence(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.5: Extract traceable candidate decisions, actions, risks, and questions."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    notes = (
        db.query(MeetingNote)
        .filter(MeetingNote.project_id == project.id)
        .order_by(MeetingNote.meeting_date.desc(), MeetingNote.id.desc())
        .all()
    )
    review_records = _read_artifact_records(
        db,
        project_id=project.id,
        artifact_type=_MEETING_REVIEW_ARTIFACT_TYPE,
    )
    reviews: dict[str, str] = {}
    for rec in reversed(review_records):
        if rec.get("item_id") and rec.get("review_status"):
            reviews[str(rec["item_id"])] = str(rec["review_status"])

    notes_out: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    for note in notes:
        items = _extract_items_from_note(note, reviews)
        all_items.extend(items)
        notes_out.append(
            {
                "id": note.id,
                "title": note.title,
                "meeting_date": _iso(note.meeting_date),
                "summary": note.summary,
                "item_count": len(items),
                "items": items,
            }
        )

    return {
        "project_id": project.id,
        "meeting_count": len(notes),
        "total_extracted_items": len(all_items),
        "notes": notes_out,
    }


def review_meeting_item(
    db: Session,
    project_id: int,
    note_id: int,
    item_id: str,
    user: User,
    *,
    review_status: str,
) -> dict[str, Any]:
    """Confirm or dismiss an extracted meeting item without altering the original note."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    if review_status not in {"candidate", "confirmed", "dismissed"}:
        raise HTTPException(status_code=422, detail="Invalid review_status.")
    note = db.query(MeetingNote).filter_by(id=note_id, project_id=project.id).first()
    if note is None:
        raise HTTPException(status_code=404, detail="Meeting note not found.")

    run = _ensure_system_run(db, project, user, f"Review meeting item {item_id}")
    payload = {
        "meeting_note_id": note.id,
        "item_id": item_id,
        "review_status": review_status,
        "reviewed_by": user.username,
        "reviewed_at": _iso(_utc_now()),
    }
    db.add(
        AgentArtifact(
            agent_run_id=run.id,
            project_id=project.id,
            created_by=user.id,
            name=f"meeting-review-{item_id}",
            artifact_type=_MEETING_REVIEW_ARTIFACT_TYPE,
            storage_path=json.dumps(payload, ensure_ascii=False),
            mime_type="application/json",
        )
    )
    db.commit()
    return payload


def _tokens(text: str) -> set[str]:
    return {tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if len(tok) > 2}


def reconcile_project_tasks(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.6: Reconcile meeting action items against tasks, dependencies, and PRs/issues."""
    project = get_project(db, project_id, user)
    require_project_member(db, project_id, user)
    now = _utc_now()
    records = _load_project_records(db, project.id)
    meeting_data = extract_meeting_intelligence(db, project.id, user)

    tasks: list[Task] = records["tasks"]
    dependencies: list[TaskDependency] = records["dependencies"]
    issues: list[GitHubIssue] = records["issues"]
    pull_requests: list[GitHubPullRequest] = records["pull_requests"]
    task_map = {t.id: t for t in tasks}

    findings: list[dict[str, Any]] = []

    # 1. Match candidate meeting action items against existing tasks
    for note in meeting_data["notes"]:
        for item in note["items"]:
            if item["category"] != "action_item" or item["review_status"] == "dismissed":
                continue
            item_tokens = _tokens(item["text"])
            best_task: Task | None = None
            best_score = 0.0
            for task in tasks:
                t_tokens = _tokens(f"{task.title} {task.description or ''}")
                if not item_tokens or not t_tokens:
                    continue
                overlap = len(item_tokens & t_tokens) / max(1, len(item_tokens | t_tokens))
                if overlap > best_score:
                    best_score = overlap
                    best_task = task
            if best_task is not None and best_score >= 0.6:
                findings.append(
                    {
                        "classification": "confirmed_duplicate",
                        "summary": f"Meeting action '{item['text']}' closely matches task #{best_task.id} '{best_task.title}'.",
                        "task_id": best_task.id,
                        "meeting_item_id": item["item_id"],
                        "similarity": round(best_score, 2),
                    }
                )
            elif best_task is not None and best_score >= 0.3:
                findings.append(
                    {
                        "classification": "possible_duplicate",
                        "summary": f"Meeting action '{item['text']}' may overlap with task #{best_task.id} '{best_task.title}'.",
                        "task_id": best_task.id,
                        "meeting_item_id": item["item_id"],
                        "similarity": round(best_score, 2),
                    }
                )
            else:
                findings.append(
                    {
                        "classification": "recommendation",
                        "summary": f"Candidate action item from meeting #{note['id']} has no matching task: '{item['text']}'.",
                        "task_id": None,
                        "meeting_item_id": item["item_id"],
                    }
                )

    # 2. Task health & dependency conflicts
    for t in tasks:
        if t.status != TaskStatus.DONE:
            if t.assignee_id is None:
                findings.append(
                    {
                        "classification": "missing_information",
                        "summary": f"Task #{t.id} '{t.title}' has no assigned owner.",
                        "task_id": t.id,
                    }
                )
            if t.due_date is None:
                findings.append(
                    {
                        "classification": "missing_information",
                        "summary": f"Task #{t.id} '{t.title}' has no due date.",
                        "task_id": t.id,
                    }
                )
            elif _as_utc(t.due_date) is not None and _as_utc(t.due_date) < now:  # type: ignore[operator]
                findings.append(
                    {
                        "classification": "blocker",
                        "summary": f"Task #{t.id} '{t.title}' is overdue.",
                        "task_id": t.id,
                    }
                )
            if t.status == TaskStatus.BLOCKED:
                findings.append(
                    {
                        "classification": "blocker",
                        "summary": f"Task #{t.id} '{t.title}' is marked blocked.",
                        "task_id": t.id,
                    }
                )

    for dep in dependencies:
        child = task_map.get(dep.task_id)
        parent = task_map.get(dep.depends_on_task_id)
        if child and parent and child.status == TaskStatus.IN_PROGRESS and parent.status != TaskStatus.DONE:
            findings.append(
                {
                    "classification": "dependency_conflict",
                    "summary": f"Task #{child.id} '{child.title}' is in progress while prerequisite #{parent.id} '{parent.title}' is {parent.status.value}.",
                    "task_id": child.id,
                    "depends_on_task_id": parent.id,
                }
            )

    # 3. Link tasks to issues/PRs by keyword overlap
    task_links: list[dict[str, Any]] = []
    for t in tasks[:25]:
        t_tokens = _tokens(t.title)
        if not t_tokens:
            continue
        matched_issues = [
            {"number": i.issue_number, "title": i.title, "url": i.html_url}
            for i in issues
            if len(t_tokens & _tokens(i.title or "")) >= 2
        ][:3]
        matched_prs = [
            {"number": pr.pr_number, "title": pr.title, "url": pr.html_url}
            for pr in pull_requests
            if len(t_tokens & _tokens(pr.title or "")) >= 2
        ][:3]
        if matched_issues or matched_prs:
            task_links.append(
                {
                    "task_id": t.id,
                    "task_title": t.title,
                    "issues": matched_issues,
                    "pull_requests": matched_prs,
                }
            )

    return {
        "project_id": project.id,
        "generated_at": _iso(now),
        "finding_count": len(findings),
        "findings": findings,
        "task_links": task_links,
    }


def generate_project_report(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.10: Evidence-based project engineering report."""
    understanding = build_project_understanding(db, project_id, user)
    reconciliation = reconcile_project_tasks(db, project_id, user)
    now = _utc_now()
    milestones = (
        db.query(Milestone)
        .filter(Milestone.project_id == project_id)
        .order_by(Milestone.due_date.asc().nulls_last(), Milestone.id.asc())
        .all()
    )
    return {
        "report_type": "project",
        "project_id": project_id,
        "project_name": understanding["project_name"],
        "reporting_period": "Current project state",
        "generated_at": _iso(now),
        "metrics": understanding["evidence"],
        "milestones": [
            {"id": m.id, "title": m.title, "status": m.status.value, "due_date": _iso(m.due_date)}
            for m in milestones
        ],
        "recent_activity": understanding["derived"]["recent_commits"][:5],
        "blockers_and_risks": understanding["derived"]["risks_and_blockers"],
        "confirmed_decisions": understanding["confirmed_decisions"],
        "reconciliation_highlights": reconciliation["findings"][:10],
        "stale_or_unavailable_sources": understanding["freshness"]["stale_sources"],
        "sources": understanding["provenance"],
        "interpretation": (
            f"Project '{understanding['project_name']}' currently has "
            f"{understanding['evidence']['active_task_count']} active task(s), "
            f"{understanding['evidence']['blocked_task_count']} blocked task(s), and "
            f"{understanding['evidence']['open_pr_count']} open pull request(s)."
        ),
    }


def generate_personal_report(db: Session, project_id: int, user: User) -> dict[str, Any]:
    """Task 03.10: Evidence-based personal engineering report."""
    workspace = build_personal_workspace(db, project_id, user)
    return {
        "report_type": "personal",
        "project_id": project_id,
        "username": user.username,
        "project_role": workspace["project_role"],
        "reporting_period": "Current personal workspace",
        "generated_at": workspace["generated_at"],
        "metrics": {
            "completed_count": len(workspace["recently_completed"]),
            "active_count": len(workspace["active_tasks"]),
            "overdue_count": len(workspace["overdue_tasks"]),
            "blocked_count": len(workspace["blocked_tasks"]),
            "upcoming_deadlines_count": len(workspace["upcoming_deadlines"]),
        },
        "completed_work": workspace["recently_completed"],
        "active_work": workspace["active_tasks"],
        "overdue_work": workspace["overdue_tasks"],
        "blockers": workspace["blocked_tasks"],
        "upcoming_deadlines": workspace["upcoming_deadlines"],
        "suggested_next_actions": workspace["suggested_next_actions"],
    }

