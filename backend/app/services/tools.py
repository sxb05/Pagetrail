from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException
from langchain_tavily import TavilySearch
from langchain_core.tools import tool
from langgraph.prebuilt import ToolRuntime

from app.core.config import settings
from app.db import session as db_session
from app.db.models import ProjectDocument, User
from app.db.session import save_memory, search_memory, set_session_user_id
from app.services.engineering_context import authorize_project_repository
from app.services.engineering_specialists import (
    fetch_open_issues,
    fetch_pull_requests,
    fetch_recent_commits,
    fetch_repository_file,
    fetch_repository_metadata,
    fetch_workflow_runs,
)
from app.services.github_sync import GitHubSyncError
from app.services.rag import retrieve_scoped_documents


_TOOL_SOURCES: ContextVar[list[dict[str, Any]]] = ContextVar("pagetrail_tool_sources", default=[])


def reset_tool_sources() -> None:
    _TOOL_SOURCES.set([])


def get_tool_sources() -> list[dict[str, Any]]:
    return list(_TOOL_SOURCES.get())


def _record_tool_sources(sources: list[dict[str, Any]] | None) -> None:
    if not sources:
        return
    current = list(_TOOL_SOURCES.get())
    seen = {(s.get("type"), s.get("label"), s.get("url")) for s in current}
    for item in sources:
        if not isinstance(item, dict):
            continue
        key = (item.get("type"), item.get("label"), item.get("url"))
        if key not in seen:
            seen.add(key)
            current.append(item)
    _TOOL_SOURCES.set(current)


def _get_request_identity(runtime: ToolRuntime) -> tuple[str, int]:
    configurable = runtime.config.get("configurable", {})

    thread_id = configurable.get("conversation_thread_id")
    user_id = configurable.get("user_id")

    if not isinstance(thread_id, str) or not thread_id:
        raise ValueError("Missing conversation context.")

    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise ValueError("Missing authenticated user context.")

    return thread_id, user_id


def _get_request_scope(runtime: ToolRuntime) -> dict[str, object]:
    thread_id, user_id = _get_request_identity(runtime)
    configurable = runtime.config.get("configurable", {})
    context_type = configurable.get("context_type") or "personal"
    if context_type not in {"personal", "project", "repository"}:
        raise ValueError("Invalid conversation context scope.")

    project_id = configurable.get("project_id")
    repository_id = configurable.get("repository_id")
    if context_type in {"project", "repository"} and (
        isinstance(project_id, bool) or not isinstance(project_id, int)
    ):
        raise ValueError("Missing authorized project scope.")
    if context_type == "repository" and (
        isinstance(repository_id, bool) or not isinstance(repository_id, int)
    ):
        raise ValueError("Missing authorized repository scope.")

    return {
        "thread_id": thread_id,
        "user_id": user_id,
        "context_type": context_type,
        "project_id": project_id,
        "repository_id": repository_id,
    }


def _authorize_tool_repository(runtime: ToolRuntime) -> dict[str, Any]:
    scope = _get_request_scope(runtime)
    if scope["context_type"] != "repository":
        raise ValueError("A linked Project + Repository context is required to access GitHub data.")

    db = db_session.SessionLocal()
    try:
        user_id = int(scope["user_id"])  # type: ignore[arg-type]
        set_session_user_id(db, user_id)
        user = db.get(User, user_id)
        if user is None:
            raise ValueError("Authenticated user not found.")
        authorized = authorize_project_repository(
            db,
            project_id=int(scope["project_id"]),  # type: ignore[arg-type]
            repository_id=int(scope["repository_id"]),  # type: ignore[arg-type]
            user=user,
        )
        return {
            "repository": {
                "id": authorized.repository.id,
                "github_repository_id": authorized.repository.github_repository_id,
                "full_name": authorized.repository.repository_full_name,
                "owner": authorized.repository.owner,
                "name": authorized.repository.name,
                "default_branch": authorized.repository.default_branch,
                "installation_id": authorized.installation_id,
            }
        }
    finally:
        db.close()


@tool
def web_search(query: str, num_results: int = 5):
    """Perform a web search using Tavily and return the top results."""
    if not settings.TAVILY_API_KEY:
        raise RuntimeError(
            "Web search is not configured: TAVILY_API_KEY is missing."
        )
    tavily = TavilySearch(api_key=settings.TAVILY_API_KEY)
    return tavily.search(query, num_results=num_results)


@tool
def save_memory_tool(content: str, runtime: ToolRuntime):
    """Save a useful memory for the authenticated user's conversation."""
    thread_id, user_id = _get_request_identity(runtime)
    save_memory(thread_id, user_id, content)
    return "Memory saved successfully."


@tool
def search_memory_tool(query: str, runtime: ToolRuntime):
    """Search memories belonging to the authenticated user's conversation."""
    thread_id, user_id = _get_request_identity(runtime)
    return search_memory(thread_id, user_id, query)


@tool
def search_uploaded_documents(
    query: str,
    runtime: ToolRuntime,
    k: int = 5,
):
    """Search authorized documents and indexed repository files for the current conversation scope."""
    scope = _get_request_scope(runtime)
    results = retrieve_scoped_documents(
        query,
        thread_id=str(scope["thread_id"]),
        user_id=int(scope["user_id"]),  # type: ignore[arg-type]
        context_type=str(scope["context_type"]),
        project_id=scope["project_id"],  # type: ignore[arg-type]
        repository_id=scope["repository_id"],  # type: ignore[arg-type]
        k=k,
    )
    if isinstance(results, str) and scope["context_type"] in {"project", "repository"}:
        db = db_session.SessionLocal()
        try:
            set_session_user_id(db, int(scope["user_id"]))  # type: ignore[arg-type]
            doc_count = (
                db.query(ProjectDocument)
                .filter(ProjectDocument.project_id == scope["project_id"])
                .count()
            )
            if doc_count == 0:
                return "No project documents have been uploaded to this project yet."
            return "No matching chunks were found in the uploaded project documents for this query."
        finally:
            db.close()
    if isinstance(results, list):
        _record_tool_sources(
            [
                {
                    "type": (item.get("metadata") or {}).get("source_type") or "document",
                    "label": (item.get("metadata") or {}).get("source") or "Document",
                    "source_id": (item.get("metadata") or {}).get("source_id"),
                    "commit_sha": (item.get("metadata") or {}).get("commit_sha"),
                }
                for item in results
                if isinstance(item, dict)
            ]
        )
    return results


@tool
def github_repository_metadata(runtime: ToolRuntime):
    """Retrieve live repository metadata (owner, name, default branch, latest commit, URL) for the linked GitHub repository."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_repository_metadata(ctx)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


@tool
def github_read_file(path: str, runtime: ToolRuntime):
    """Read a file or directory listing (e.g. 'README.md', 'backend/app/main.py') from the linked GitHub repository."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_repository_file(ctx, path)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


@tool
def github_pull_requests(runtime: ToolRuntime, pull_number: int | None = None, limit: int = 5):
    """List recent pull requests or inspect a specific pull request's metadata, changed files, and diff/patches."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_pull_requests(ctx, pull_number=pull_number, limit=limit)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


@tool
def github_recent_commits(runtime: ToolRuntime, limit: int = 10):
    """List recent commits (SHA, message, author, timestamp, URL) on the linked GitHub repository."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_recent_commits(ctx, limit=limit)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


@tool
def github_workflow_runs(runtime: ToolRuntime, run_id: int | None = None):
    """Retrieve recent GitHub Actions workflow runs, failed jobs/steps, and failed job log excerpts."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_workflow_runs(ctx, run_id=run_id, include_all_runs=True)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


@tool
def github_open_issues(runtime: ToolRuntime, issue_number: int | None = None):
    """Retrieve live open GitHub issues (or a specific issue and its comments) from the linked repository."""
    try:
        ctx = _authorize_tool_repository(runtime)
        result = fetch_open_issues(ctx, issue_number=issue_number)
        _record_tool_sources(result.get("sources"))
        return result
    except (GitHubSyncError, HTTPException, ValueError) as exc:
        return {"error": str(getattr(exc, "detail", exc)), "sources": []}


tools = [
    save_memory_tool,
    search_memory_tool,
    search_uploaded_documents,
    web_search,
    github_repository_metadata,
    github_read_file,
    github_pull_requests,
    github_recent_commits,
    github_workflow_runs,
    github_open_issues,
]
