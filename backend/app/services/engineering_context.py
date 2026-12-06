import json
import logging
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    Conversation,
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
        return {"type": "personal"}

    if context_type not in {"project", "repository"} or conversation.project_id is None:
        raise HTTPException(status_code=409, detail="Conversation context is unavailable.")

    project = get_project(db, conversation.project_id, user)
    if context_type == "project" and conversation.repository_id is not None:
        raise HTTPException(status_code=409, detail="Conversation context is inconsistent.")

    context: dict[str, Any] = {
        "type": context_type,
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
        context["repository"] = {
            "id": authorized.repository.id,
            "github_repository_id": authorized.repository.github_repository_id,
            "full_name": authorized.repository.repository_full_name,
            "owner": authorized.repository.owner,
            "name": authorized.repository.name,
            "default_branch": authorized.repository.default_branch,
            "installation_id": authorized.installation_id,
        }

    return context
