"""Deterministic retrieval planning for clear engineering requests.

The planner only selects existing read-only tools. It does not call GitHub
itself and it does not run unless the conversation is a Project + Repository
context. Authorization still happens inside those tools.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

_MAX_STEPS = 8
_PATH_RE = re.compile(r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]+\.[\w]{1,8})(?![\w./-])")
_PR_RE = re.compile(r"\b(?:pull\s*requests?|prs?)\s*#\s*(\d+)\b|\bpr\s*#\s*(\d+)\b", re.IGNORECASE)
_ISSUE_RE = re.compile(r"\bissues?\s*#\s*(\d+)\b", re.IGNORECASE)
_RUN_RE = re.compile(r"\b(?:workflow\s*)?runs?\s*#\s*(\d+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class RetrievalStep:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    @property
    def signature(self) -> str:
        return tool_call_signature(self.name, self.arguments)


def tool_call_signature(name: str, arguments: dict[str, Any] | None) -> str:
    cleaned = {
        key: value
        for key, value in (arguments or {}).items()
        if key not in {"runtime", "limit"} and value is not None
    }
    return f"{name}:{json.dumps(cleaned, sort_keys=True, default=str)}"


def plan_engineering_retrieval(message: str, *, context_type: str) -> list[RetrievalStep]:
    """Return the retrieval steps a clear repository request requires.

    Personal and project-only conversations never receive GitHub steps.
    Ambiguous questions return an empty plan so the model can decide.
    """
    if context_type != "repository":
        return []
    text = (message or "").strip()
    if not text:
        return []

    lowered = text.lower()
    steps: list[RetrievalStep] = []

    def add(name: str, **arguments: Any) -> None:
        if len(steps) >= _MAX_STEPS:
            return
        step = RetrievalStep(name, arguments)
        if any(existing.signature == step.signature for existing in steps):
            return
        steps.append(step)

    if re.search(r"\breadme\b", lowered):
        add("github_read_file", path="README.md")

    for match in _PATH_RE.finditer(text):
        add("github_read_file", path=match.group(1))

    mentions_backend_file = re.search(r"\bbackend(?:\s+source)?\s+file\b", lowered) is not None
    has_backend_path = any(
        step.name == "github_read_file" and str(step.arguments.get("path", "")).startswith("backend")
        for step in steps
    )
    if mentions_backend_file and not has_backend_path:
        add("github_read_file", path="backend/")

    is_code_investigation = (
        re.search(
            r"\b(investigate|trace|inspect|audit|explain|analyze|analyse|how\s+does|how\s+is|walk\s+through|architecture|implementation|source\s+code|codebase)\b",
            lowered,
        )
        is not None
    )

    if re.search(
        r"\b(db\s*session|database\s+session|session\s+management|sqlalchemy\s+session|rls|row[- ]level\s+security|db\.py|identity\s+propagation|session\.py)\b",
        lowered,
    ):
        for path in (
            "backend/app/db/session.py",
            "backend/app/db/identity.py",
            "backend/app/api/routes/auth.py",
            "backend/app/api/routes/chat.py",
            "backend/app/services/agent.py",
        ):
            add("github_read_file", path=path)

    if is_code_investigation and re.search(r"\b(rag|retriev\w*|embedding\w*|pgvector|chunk\w*)\b", lowered):
        for path in (
            "backend/app/services/rag.py",
            "backend/app/api/routes/projects.py",
            "backend/app/api/routes/chat.py",
            "backend/app/services/agent.py",
        ):
            add("github_read_file", path=path)

    if is_code_investigation and re.search(r"\b(auth\w*|login|jwt|token|permission\w*|membership)\b", lowered):
        for path in (
            "backend/app/api/routes/auth.py",
            "backend/app/db/identity.py",
            "backend/app/db/session.py",
            "backend/app/services/project_operations.py",
        ):
            add("github_read_file", path=path)

    if is_code_investigation and re.search(r"\b(github\s+app|github\s+integration|github\s+sync|installation)\b", lowered):
        for path in (
            "backend/app/services/github_integration.py",
            "backend/app/services/github_sync.py",
            "backend/app/api/routes/integrations.py",
        ):
            add("github_read_file", path=path)

    if re.search(r"\b(repository metadata|repo metadata|default branch|repository info)\b", lowered):
        add("github_repository_metadata")

    pr_numbers = [int(value) for group in _PR_RE.findall(lowered) for value in group if value]
    wants_pr_list = re.search(
        r"\b(recent pull requests|show pull requests|list pull requests|open pull requests|pull requests)\b",
        lowered,
    ) is not None
    if wants_pr_list and not pr_numbers:
        add("github_pull_requests", limit=5)
    for number in dict.fromkeys(pr_numbers):
        add("github_pull_requests", pull_number=number, limit=5)

    if re.search(r"\b(recent commits|commit history|latest commits|find commits)\b", lowered):
        add("github_recent_commits", limit=10)

    wants_actions = re.search(
        r"\b(github actions|workflow runs?|failed workflow|actions logs?|ci failure|failed build|investigate failed)\b",
        lowered,
    ) is not None
    if wants_actions:
        run_ids = [int(value) for value in _RUN_RE.findall(lowered)]
        if run_ids:
            add("github_workflow_runs", run_id=run_ids[0])
        else:
            add("github_workflow_runs")

    issue_numbers = [int(value) for value in _ISSUE_RE.findall(lowered)]
    wants_issue_list = re.search(r"\b(open issues|list issues|github issues)\b", lowered) is not None
    if wants_issue_list and not issue_numbers:
        add("github_open_issues")
    for number in dict.fromkeys(issue_numbers):
        add("github_open_issues", issue_number=number)

    if is_code_investigation and not steps:
        add("github_read_file", path="backend/app/")

    return steps


def _tool_by_name(name: str):
    from app.services.tools import tools as tool_list

    for item in tool_list:
        if item.name == name:
            return item
    raise KeyError(name)


def _extract_error(result: Any) -> str | None:
    if isinstance(result, dict):
        err = result.get("error")
        return str(err) if err else None
    if isinstance(result, str):
        try:
            parsed = json.loads(result)
            if isinstance(parsed, dict) and parsed.get("error"):
                return str(parsed["error"])
        except Exception:
            pass
    return None


def _parent_directory_for(path: str) -> str:
    cleaned = path.strip().strip("/")
    if "/" not in cleaned:
        return "backend/app/"
    parent = cleaned.rsplit("/", 1)[0]
    return f"{parent}/" if parent else ""


def execute_planned_retrieval(
    plan: list[RetrievalStep],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run each planned tool once. A failed step does not discard earlier results."""
    evidence: list[dict[str, Any]] = []
    signatures: list[str] = []
    seen_signatures: set[str] = set()
    runtime = SimpleNamespace(config=config or {})

    def _run_step(step: RetrievalStep) -> tuple[str, str | None, Any]:
        try:
            tool = _tool_by_name(step.name)
            result = tool.func(runtime=runtime, **step.arguments)
            safe_error = _extract_error(result)
            status = "error" if safe_error else "ok"
            return status, safe_error, result
        except Exception:
            logger.warning("Deterministic retrieval failed for tool %s", step.name, exc_info=True)
            safe_error = "Retrieval failed."
            return "error", safe_error, {"error": safe_error, "sources": []}

    for step in plan:
        if step.signature in seen_signatures:
            continue
        seen_signatures.add(step.signature)
        signatures.append(step.signature)
        status, safe_error, result = _run_step(step)
        evidence.append(
            {
                "tool": step.name,
                "arguments": step.arguments,
                "status": status,
                "error": safe_error,
                "result": result,
            }
        )
        if status == "error" and step.name == "github_read_file":
            failed_path = str(step.arguments.get("path") or "")
            if failed_path and not failed_path.endswith("/"):
                fallback_dir = _parent_directory_for(failed_path)
                fallback_step = RetrievalStep(
                    name="github_read_file",
                    arguments={"path": fallback_dir},
                )
                if fallback_step.signature not in seen_signatures:
                    seen_signatures.add(fallback_step.signature)
                    signatures.append(fallback_step.signature)
                    fb_status, fb_error, fb_result = _run_step(fallback_step)
                    evidence.append(
                        {
                            "tool": fallback_step.name,
                            "arguments": fallback_step.arguments,
                            "status": fb_status,
                            "error": fb_error,
                            "result": fb_result,
                            "fallback_for": failed_path,
                        }
                    )
    return evidence, signatures


def classify_project_intent(question: str) -> str:
    """Task 03.4: Classify conversational project-coordination intents."""
    lowered = (question or "").strip().lower()
    if not lowered:
        return "project_question"
    if re.search(r"\b(propose|create\s+a?\s*task|update\s+task|assign\s+task|create\s+milestone|add\s+dependency|prepare\s+.*proposal)\b", lowered):
        return "operation_proposal"
    if re.search(r"\b(what\s+should\s+i\s+work\s+on|my\s+tasks?|my\s+work|my\s+deadlines?|my\s+pull\s+requests?|assigned\s+to\s+me)\b", lowered):
        return "user_work"
    if re.search(r"\b(meeting|decided|decision|action\s+items?|yesterday'?s\s+meeting|next\s+engineering\s+meeting)\b", lowered):
        return "meeting_intelligence"
    if re.search(r"\b(block(ing|ed|er)|waiting\s+on|dependenc(y|ies)|overdue)\b", lowered):
        return "blocker_dependency"
    if re.search(r"\b(project\s+report|status\s+report|summarize\s+the\s+current\s+project\s+status|project\s+status)\b", lowered):
        return "project_report"
    return "project_question"


def serialize_retrieval_evidence(
    evidence: list[dict[str, Any]],
    max_chars: int = 120_000,
) -> tuple[str, bool]:
    """Serialize retrieval evidence as valid JSON, trimming large text fields rather than dropping files."""
    if not evidence:
        return "[]", False
    serialized = json.dumps(evidence, ensure_ascii=False, default=str)
    if len(serialized) <= max_chars:
        return serialized, False

    per_item_budget = max(2_000, (max_chars - 2_000) // max(1, len(evidence)))
    trimmed_evidence: list[dict[str, Any]] = []
    for item in evidence:
        item_copy = dict(item)
        result = item_copy.get("result")
        if isinstance(result, dict):
            result_copy = dict(result)
            for key in ("content", "patch", "logs", "log_excerpt", "body"):
                val = result_copy.get(key)
                if isinstance(val, str) and len(val) > per_item_budget:
                    result_copy[key] = val[:per_item_budget] + "\n... [truncated]"
                    result_copy["truncated"] = True
            item_copy["result"] = result_copy
        elif isinstance(result, str) and len(result) > per_item_budget:
            item_copy["result"] = result[:per_item_budget] + "\n... [truncated]"
            item_copy["truncated"] = True
        trimmed_evidence.append(item_copy)

    serialized_trimmed = json.dumps(trimmed_evidence, ensure_ascii=False, default=str)
    if len(serialized_trimmed) <= max_chars:
        return serialized_trimmed, True

    # Final safety guard that still emits valid JSON summarizing remaining items.
    compact: list[dict[str, Any]] = []
    for item in trimmed_evidence:
        compact_item = {
            "tool": item.get("tool"),
            "arguments": item.get("arguments"),
            "status": item.get("status"),
            "error": item.get("error"),
            "truncated": True,
        }
        res = item.get("result")
        if isinstance(res, dict):
            compact_item["result"] = {
                k: v for k, v in res.items() if k in {"path", "sha", "commit_sha", "url", "sources", "error", "truncated"}
            }
        compact.append(compact_item)
    return json.dumps(compact, ensure_ascii=False, default=str)[:max_chars], True
