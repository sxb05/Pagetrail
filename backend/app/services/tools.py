from langchain_tavily import TavilySearch
from langchain_core.tools import tool
from langgraph.prebuilt import ToolRuntime
from app.core.config import settings
from app.db.session import save_memory, search_memory
from app.services.rag import retrieve_scoped_documents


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
    return retrieve_scoped_documents(
        query,
        thread_id=str(scope["thread_id"]),
        user_id=int(scope["user_id"]),  # type: ignore[arg-type]
        context_type=str(scope["context_type"]),
        project_id=scope["project_id"],  # type: ignore[arg-type]
        repository_id=scope["repository_id"],  # type: ignore[arg-type]
        k=k,
    )


tools = [
    save_memory_tool,
    search_memory_tool,
    search_uploaded_documents,
    web_search,
]
