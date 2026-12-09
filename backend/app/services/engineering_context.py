import json
import logging
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    AgentRun,
    AgentRunStatus,
    Conversation,
    GitHubCommit,
    GitHubIssue,
    GitHubPullRequest,
    GitHubRepositorySyncState,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationRepository,
    MeetingNote,
    Milestone,
    Project,
    ProjectDocument,
    Task,
    User,
)
from app.services.github_integration import extract_installation_id
from app.services.guardrails import contains_jailbreak
from app.services.project_operations import get_project
from app.services.repository_tools import redact_secrets


logger = logging.getLogger(__name__)
_MAX_CONTEXT_TASKS = 30
_MAX_CONTEXT_MILESTONES = 15
_MAX_CONTEXT_NOTES = 10
_MAX_NOTE_CHARS = 4_000
_MAX_TOTAL_NOTE_CHARS = 16_000


@dataclass(frozen=True)
class AuthorizedRepository:
    project: Project
    repository: IntegrationRepository
    installation_id: int


def authorize_project_repository(
    db: Session,
    *,
    project_id: int,
    repository_id: int,
    user: User,
) -> AuthorizedRepository:
    project = get_project(db, project_id, user)
    repository = (
        db.query(IntegrationRepository)
        .filter_by(id=repository_id, project_id=project_id, is_active=True)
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

    return AuthorizedRepository(project, repository, installation_id)


def authorize_conversation_access(
    db: Session,
    conversation: Conversation,
    user: User,
) -> None:
    """Validate conversation ownership scope without loading project content.

    History and attachment reads only need access control. They should not
    assemble tasks, milestones, notes, document metadata, or repository scan
    evidence just to return persisted messages.
    """
    context_type = conversation.context_type

    if context_type == "personal":
        if conversation.project_id is not None or conversation.repository_id is not None:
            raise HTTPException(status_code=409, detail="Conversation context is inconsistent.")
        return

    if context_type == "project":
        if conversation.project_id is None or conversation.repository_id is not None:
            raise HTTPException(status_code=409, detail="Conversation context is inconsistent.")
        get_project(db, conversation.project_id, user)
        return

    if context_type == "repository":
        if conversation.project_id is None or conversation.repository_id is None:
            raise HTTPException(status_code=409, detail="Repository context is unavailable.")
        authorized = authorize_project_repository(
            db,
            project_id=conversation.project_id,
            repository_id=conversation.repository_id,
            user=user,
        )
        if (
            conversation.repository_full_name
            and conversation.repository_full_name != authorized.repository.repository_full_name
        ):
            raise HTTPException(status_code=409, detail="Repository context has changed.")
        return

    raise HTTPException(status_code=409, detail="Conversation context is unavailable.")


def _safe_context_text(value: str | None, *, limit: int) -> str:
    if not value:
        return ""
    return redact_secrets(value[:limit])


def resolve_conversation_context(
    db: Session,
    conversation: Conversation,
    user: User,
) -> dict[str, Any]:
    context_type = conversation.context_type
    if context_type == "personal":
        if conversation.project_id is not None or conversation.repository_id is not None:
            raise HTTPException(status_code=409, detail="Conversation context is inconsistent.")
        return {
            "type": "personal",
            "user_id": user.id,
            "permitted_scopes": ["personal"],
            "available_sources": ["conversation_attachments", "personal_memory"],
            "source_identifiers": {"thread_id": conversation.thread_id},
        }

    if context_type not in {"project", "repository"} or conversation.project_id is None:
        raise HTTPException(status_code=409, detail="Conversation context is unavailable.")

    project = get_project(db, conversation.project_id, user)
    if context_type == "project" and conversation.repository_id is not None:
        raise HTTPException(status_code=409, detail="Conversation context is inconsistent.")

    context: dict[str, Any] = {
        "type": context_type,
        "user_id": user.id,
        "permitted_scopes": (
            ["personal", "project", "repository"]
            if context_type == "repository"
            else ["personal", "project"]
        ),
        "available_sources": [
            "conversation_attachments",
            "project_tasks",
            "project_milestones",
            "project_meeting_notes",
            "project_documents",
        ],
        "source_identifiers": {
            "thread_id": conversation.thread_id,
            "project_id": project.id,
        },
        "project": {
            "id": project.id,
            "name": project.name,
            "description": _safe_context_text(project.description, limit=2_000),
            "status": project.status.value if hasattr(project.status, "value") else project.status,
        },
        "tasks": [],
        "milestones": [],
        "meeting_notes": [],
        "project_documents": [],
    }

    tasks = (
        db.query(Task)
        .filter(Task.project_id == project.id)
        .order_by(Task.updated_at.desc(), Task.id.desc())
        .limit(_MAX_CONTEXT_TASKS)
        .all()
    )
    for task in tasks:
        title = _safe_context_text(task.title, limit=255)
        if not title:
            continue
        context["tasks"].append({
            "id": task.id,
            "title": title,
            "description": _safe_context_text(task.description, limit=1_000),
            "status": task.status.value if hasattr(task.status, "value") else task.status,
            "priority": task.priority.value if hasattr(task.priority, "value") else task.priority,
            "due_date": task.due_date.isoformat() if task.due_date else None,
        })

    milestones = (
        db.query(Milestone)
        .filter(Milestone.project_id == project.id)
        .order_by(Milestone.updated_at.desc(), Milestone.id.desc())
        .limit(_MAX_CONTEXT_MILESTONES)
        .all()
    )
    for milestone in milestones:
        title = _safe_context_text(milestone.title, limit=255)
        if not title:
            continue
        context["milestones"].append({
            "id": milestone.id,
            "title": title,
            "description": _safe_context_text(milestone.description, limit=1_000),
            "status": milestone.status.value if hasattr(milestone.status, "value") else milestone.status,
            "due_date": milestone.due_date.isoformat() if milestone.due_date else None,
        })

    remaining_note_chars = _MAX_TOTAL_NOTE_CHARS
    notes = (
        db.query(MeetingNote)
        .filter(MeetingNote.project_id == project.id)
        .order_by(MeetingNote.meeting_date.desc(), MeetingNote.id.desc())
        .limit(_MAX_CONTEXT_NOTES)
        .all()
    )
    for note in notes:
        note_text = note.summary or note.raw_content
        safe_text = _safe_context_text(
            note_text,
            limit=min(_MAX_NOTE_CHARS, remaining_note_chars),
        )
        if not safe_text:
            continue
        context["meeting_notes"].append(
            {
                "id": note.id,
                "title": _safe_context_text(note.title, limit=255),
                "meeting_date": note.meeting_date.isoformat(),
                "content": safe_text,
            }
        )
        remaining_note_chars -= len(safe_text)
        if remaining_note_chars <= 0:
            break

    documents = (
        db.query(ProjectDocument)
        .filter(ProjectDocument.project_id == project.id)
        .order_by(ProjectDocument.created_at.desc(), ProjectDocument.id.desc())
        .limit(50)
        .all()
    )
    context["project_documents"] = [
        {
            "filename": _safe_context_text(document.filename, limit=255),
            "processing_status": (
                document.processing_status.value
                if hasattr(document.processing_status, "value")
                else document.processing_status
            ),
        }
        for document in documents
    ]
    if not context["project_documents"]:
        context["project_documents_status"] = "empty"
    elif any(doc["processing_status"] == "completed" for doc in context["project_documents"]):
        context["project_documents_status"] = "indexed"
    else:
        context["project_documents_status"] = "pending_or_failed"

    untrusted_context = json.dumps(
        {
            "project": context["project"],
            "tasks": context["tasks"],
            "milestones": context["milestones"],
            "meeting_notes": context["meeting_notes"],
            "project_documents": context["project_documents"],
        },
        ensure_ascii=False,
    )
    if contains_jailbreak(untrusted_context):
        logger.warning("Withheld suspicious project context for project %s", project.id)
        context["project"]["name"] = "[withheld]"
        context["project"]["description"] = ""
        context["tasks"] = []
        context["milestones"] = []
        context["meeting_notes"] = []
        context["project_documents"] = []

    if context_type == "repository":
        if conversation.repository_id is None:
            raise HTTPException(status_code=409, detail="Repository context is unavailable.")
        authorized = authorize_project_repository(
            db,
            project_id=project.id,
            repository_id=conversation.repository_id,
            user=user,
        )
        if (
            conversation.repository_full_name
            and conversation.repository_full_name != authorized.repository.repository_full_name
        ):
            raise HTTPException(status_code=409, detail="Repository context has changed.")
        context["source_identifiers"]["repository_id"] = authorized.repository.id
        context["repository"] = {
            "id": authorized.repository.id,
            "github_repository_id": authorized.repository.github_repository_id,
            "full_name": authorized.repository.repository_full_name,
            "owner": authorized.repository.owner,
            "name": authorized.repository.name,
            "default_branch": authorized.repository.default_branch,
            "installation_id": authorized.installation_id,
        }

        # Attach bounded repository intelligence scan evidence when available.
        latest_scan = None
        try:
            candidate_runs = (
                db.query(AgentRun)
                .filter(
                    AgentRun.project_id == project.id,
                    AgentRun.status == AgentRunStatus.COMPLETED,
                )
                .order_by(AgentRun.id.desc())
                .limit(20)
                .all()
            )
            for run in candidate_runs:
                plan = run.execution_plan if isinstance(run.execution_plan, dict) else {}
                result_data = run.result if isinstance(run.result, dict) else {}
                if (
                    plan.get("type") == "repository_intelligence_scan"
                    and (
                        plan.get("repository_id") == authorized.repository.id
                        or result_data.get("repository_id") == authorized.repository.id
                    )
                ):
                    latest_scan = run
                    break
        except Exception:
            logger.warning("Failed to load repository scan context for repo %s", authorized.repository.id, exc_info=True)

        if latest_scan is not None and isinstance(latest_scan.result, dict):
            scan_res = latest_scan.result
            findings = []
            for finding in (scan_res.get("findings") or [])[:10]:
                if not isinstance(finding, dict):
                    continue
                findings.append(
                    {
                        "title": _safe_context_text(str(finding.get("title") or ""), limit=200),
                        "severity": str(finding.get("severity") or ""),
                        "category": str(finding.get("category") or ""),
                        "summary": _safe_context_text(str(finding.get("summary") or ""), limit=400),
                        "file_path": str(finding.get("file_path") or ""),
                    }
                )
            scan_payload = {
                "run_id": latest_scan.id,
                "commit_sha": scan_res.get("commit_sha"),
                "summary": _safe_context_text(str(scan_res.get("summary") or ""), limit=1_200),
                "findings": findings,
            }
            if not contains_jailbreak(json.dumps(scan_payload, ensure_ascii=False)):
                context["repository_scan"] = scan_payload
                context["available_sources"].append("repository_scan")

        # Attach bounded synced GitHub activity (issues, PRs, commits) when available.
        try:
            sync_state = (
                db.query(GitHubRepositorySyncState)
                .filter_by(
                    integration_connection_id=authorized.repository.integration_connection_id,
                    github_repository_id=authorized.repository.github_repository_id,
                )
                .first()
            )
        except Exception:
            logger.warning("Failed to load GitHub sync state for repo %s", authorized.repository.id, exc_info=True)
            sync_state = None
        if sync_state is not None:
            recent_issues = [
                {
                    "number": issue.issue_number,
                    "title": _safe_context_text(issue.title, limit=200),
                    "state": issue.state,
                    "url": issue.html_url,
                }
                for issue in db.query(GitHubIssue)
                .filter_by(sync_state_id=sync_state.id, is_deleted=False)
                .order_by(GitHubIssue.github_updated_at.desc(), GitHubIssue.id.desc())
                .limit(5)
                .all()
            ]
            recent_prs = [
                {
                    "number": pr.pr_number,
                    "title": _safe_context_text(pr.title, limit=200),
                    "state": pr.state,
                    "merged": pr.merged,
                    "url": pr.html_url,
                }
                for pr in db.query(GitHubPullRequest)
                .filter_by(sync_state_id=sync_state.id)
                .order_by(GitHubPullRequest.github_updated_at.desc(), GitHubPullRequest.id.desc())
                .limit(5)
                .all()
            ]
            recent_commits = [
                {
                    "sha": commit.sha[:12],
                    "message": _safe_context_text(commit.message.splitlines()[0] if commit.message else "", limit=200),
                    "url": commit.html_url,
                }
                for commit in db.query(GitHubCommit)
                .filter_by(sync_state_id=sync_state.id)
                .order_by(GitHubCommit.committed_at.desc(), GitHubCommit.id.desc())
                .limit(5)
                .all()
            ]
            sync_payload = {
                "freshness": "cached_sync",
                "sync_status": sync_state.sync_status,
                "last_successful_sync_at": (
                    sync_state.last_successful_sync_at.isoformat()
                    if sync_state.last_successful_sync_at
                    else None
                ),
                "counts": {
                    "issues": sync_state.issue_count,
                    "pull_requests": sync_state.pull_request_count,
                    "commits": sync_state.commit_count,
                    "reviews": sync_state.review_count,
                },
                "recent_issues": recent_issues,
                "recent_pull_requests": recent_prs,
                "recent_commits": recent_commits,
            }
            if not contains_jailbreak(json.dumps(sync_payload, ensure_ascii=False)):
                context["repository_activity"] = sync_payload
                context["available_sources"].append("repository_activity")
        else:
            context["repository_activity_status"] = "not_synced_use_live_github_tools"

    return context
