from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    AgentApproval,
    AgentArtifact,
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    ApprovalStatus,
    AuditLog,
    User,
)
from app.services.engineering_context import authorize_project_repository
from app.services.github_integration import create_installation_access_token
from app.services.guardrails import _redact_pii_and_secrets, contains_jailbreak
from app.services.project_operations import get_project, require_project_manager
from app.services.repository_tools import redact_secrets

logger = logging.getLogger("pagetrail.autonomous_engineering")

AUTONOMOUS_GOAL_PREFIX = "autonomous_exec:"
MAX_PATCH_BYTES = 100_000
MAX_PATCH_FILES = 15
PROTECTED_BRANCHES = frozenset({"main", "master", "prod", "production"})
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,80}$")

WORKFLOW_STATES = (
    "REQUESTED",
    "INVESTIGATING",
    "PLAN_READY",
    "AWAITING_EXECUTION_APPROVAL",
    "PATCH_GENERATING",
    "PATCH_READY",
    "VALIDATION_PENDING",
    "VALIDATING",
    "VALIDATION_FAILED",
    "AWAITING_PUBLICATION_APPROVAL",
    "PUBLISHING",
    "PULL_REQUEST_CREATED",
    "CI_RUNNING",
    "CI_FAILED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "EXPIRED",
)

_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "REQUESTED": {"INVESTIGATING", "CANCELLED", "FAILED"},
    "INVESTIGATING": {"PLAN_READY", "CANCELLED", "FAILED"},
    "PLAN_READY": {"AWAITING_EXECUTION_APPROVAL", "CANCELLED", "FAILED"},
    "AWAITING_EXECUTION_APPROVAL": {"PATCH_GENERATING", "CANCELLED", "EXPIRED", "FAILED"},
    "PATCH_GENERATING": {"PATCH_READY", "CANCELLED", "FAILED"},
    "PATCH_READY": {"VALIDATION_PENDING", "AWAITING_PUBLICATION_APPROVAL", "CANCELLED", "FAILED"},
    "VALIDATION_PENDING": {"VALIDATING", "AWAITING_PUBLICATION_APPROVAL", "VALIDATION_FAILED", "CANCELLED", "FAILED"},
    "VALIDATING": {"AWAITING_PUBLICATION_APPROVAL", "VALIDATION_FAILED", "CANCELLED", "FAILED"},
    "VALIDATION_FAILED": {"PATCH_GENERATING", "CANCELLED", "FAILED"},
    "AWAITING_PUBLICATION_APPROVAL": {"PUBLISHING", "CANCELLED", "EXPIRED", "FAILED"},
    "PUBLISHING": {"PULL_REQUEST_CREATED", "FAILED", "CANCELLED"},
    "PULL_REQUEST_CREATED": {"CI_RUNNING", "COMPLETED", "CI_FAILED"},
    "CI_RUNNING": {"COMPLETED", "CI_FAILED", "CANCELLED"},
    "CI_FAILED": {"PATCH_GENERATING", "COMPLETED", "CANCELLED"},
    "COMPLETED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
    "EXPIRED": set(),
}


class PatchValidationError(ValueError):
    """Raised when a proposed unified diff violates structural or security rules."""


def validate_branch_name(branch: str) -> str:
    cleaned = (branch or "").strip()
    if not _BRANCH_RE.match(cleaned) or ".." in cleaned or cleaned.startswith("/") or cleaned.endswith("/"):
        raise PatchValidationError(f"Invalid target branch name: {branch!r}")
    if cleaned.lower() in PROTECTED_BRANCHES:
        raise PatchValidationError(f"Direct publication to protected branch {cleaned!r} is forbidden.")
    return cleaned


def _validate_patch_path(raw_path: str) -> str:
    path = raw_path.strip()
    if path.startswith(("a/", "b/")):
        path = path[2:]
    if not path or "\x00" in path or path.startswith(("/", "\\")) or ":" in path.split("/")[0]:
        raise PatchValidationError(f"Unsafe or absolute patch path: {raw_path!r}")
    parts = path.replace("\\", "/").split("/")
    if any(part in {"..", ".", ""} for part in parts):
        raise PatchValidationError(f"Path traversal detected in patch path: {raw_path!r}")
    normalized = "/".join(parts)
    if normalized.startswith(".git/") or normalized == ".git":
        raise PatchValidationError("Modifying .git internals is forbidden.")
    if normalized.startswith(".github/workflows/"):
        raise PatchValidationError("Modifying GitHub Actions workflows autonomously is forbidden.")
    return normalized


def validate_unified_diff(diff_text: str) -> dict[str, Any]:
    """Structurally and securely validate a unified diff before execution or publication."""
    raw = (diff_text or "").strip("\r\n")
    if not raw:
        raise PatchValidationError("Patch diff cannot be empty.")
    encoded = raw.encode("utf-8")
    if len(encoded) > MAX_PATCH_BYTES:
        raise PatchValidationError(f"Patch exceeds maximum size of {MAX_PATCH_BYTES} bytes.")
    if "GIT binary patch" in raw or "Binary files " in raw:
        raise PatchValidationError("Binary patches are not supported.")
    if "120000" in raw and ("new file mode 120000" in raw or "index " in raw):
        raise PatchValidationError("Symlink mode changes are forbidden.")

    files: list[str] = []
    has_hunk = False
    for line in raw.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target != "/dev/null":
                norm = _validate_patch_path(target)
                if norm not in files:
                    files.append(norm)
        elif line.startswith("--- "):
            src = line[4:].strip()
            if src != "/dev/null":
                _validate_patch_path(src)
        elif line.startswith("@@ "):
            has_hunk = True
        elif line.startswith("+") and not line.startswith("+++"):
            added_line = line[1:]
            if _redact_pii_and_secrets(added_line) != added_line and "[REDACTED_SECRET]" in _redact_pii_and_secrets(added_line):
                raise PatchValidationError("Potential hardcoded secret detected in added patch lines.")

    if not files or not has_hunk:
        raise PatchValidationError("Patch must contain at least one modified file and unified diff hunk (@@).")
    if len(files) > MAX_PATCH_FILES:
        raise PatchValidationError(f"Patch modifies {len(files)} files (max {MAX_PATCH_FILES}).")

    canonical = raw + "\n"
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "diff": canonical,
        "patch_sha256": digest,
        "files": files,
        "byte_size": len(canonical.encode("utf-8")),
    }


def _next_seq(db: Session, run_id: int) -> int:
    last = (
        db.query(AgentEvent)
        .filter(AgentEvent.agent_run_id == run_id)
        .order_by(AgentEvent.sequence_number.desc())
        .first()
    )
    max_seq = last.sequence_number if last else 0
    for obj in db.new:
        if isinstance(obj, AgentEvent) and obj.agent_run_id == run_id:
            max_seq = max(max_seq, obj.sequence_number or 0)
    return max_seq + 1


def _transition_state(
    db: Session,
    run: AgentRun,
    *,
    new_state: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    result = dict(run.result or {})
    current = str(result.get("workflow_state") or "REQUESTED")
    if new_state != current and new_state not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f"Invalid autonomous workflow transition: {current} -> {new_state}")
    result["workflow_state"] = new_state
    result["updated_at"] = datetime.now(timezone.utc).isoformat()
    run.result = result
    if new_state == "COMPLETED":
        run.status = AgentRunStatus.COMPLETED
        run.completed_at = datetime.now(timezone.utc)
    elif new_state in {"FAILED", "CANCELLED", "EXPIRED", "VALIDATION_FAILED", "CI_FAILED"}:
        run.status = AgentRunStatus.FAILED
        run.completed_at = datetime.now(timezone.utc)
    else:
        run.status = AgentRunStatus.RUNNING

    db.add(
        AgentEvent(
            agent_run_id=run.id,
            event_type=event_type,
            event_payload={"workflow_state": new_state, **(payload or {})},
            sequence_number=_next_seq(db, run.id),
        )
    )


def _github_api_request(
    method: str,
    url: str,
    *,
    token: str,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with httpx.Client(timeout=15.0) as client:
        return client.request(method, url, headers=headers, json=json_body, params=params)


def _fetch_issue_evidence(
    *,
    owner: str,
    repo: str,
    issue_number: int | None,
    default_branch: str,
    installation_id: int,
) -> dict[str, Any]:
    base = settings.GITHUB_API_BASE_URL.rstrip("/")
    token = create_installation_access_token(installation_id)

    # Fetch base branch HEAD commit SHA
    ref_resp = _github_api_request(
        "GET",
        f"{base}/repos/{owner}/{repo}/git/ref/heads/{default_branch}",
        token=token,
    )
    base_sha = (
        ((ref_resp.json().get("object") or {}).get("sha"))
        if ref_resp.status_code == 200
        else None
    )

    issue_data: dict[str, Any] = {}
    comments: list[dict[str, Any]] = []
    if issue_number is not None:
        iss_resp = _github_api_request(
            "GET",
            f"{base}/repos/{owner}/{repo}/issues/{issue_number}",
            token=token,
        )
        if iss_resp.status_code == 200:
            raw_iss = iss_resp.json()
            title = redact_secrets(str(raw_iss.get("title") or ""))
            body = redact_secrets(str(raw_iss.get("body") or ""))[:4000]
            if contains_jailbreak(f"{title}\n{body}"):
                body = "[Withheld untrusted issue body due to prompt-injection screening]"
            issue_data = {
                "number": raw_iss.get("number"),
                "title": title,
                "body": body,
                "state": raw_iss.get("state"),
                "html_url": raw_iss.get("html_url"),
            }
        comm_resp = _github_api_request(
            "GET",
            f"{base}/repos/{owner}/{repo}/issues/{issue_number}/comments",
            token=token,
            params={"per_page": 10},
        )
        if comm_resp.status_code == 200:
            for c in comm_resp.json()[:10]:
                c_body = redact_secrets(str(c.get("body") or ""))[:1000]
                if contains_jailbreak(c_body):
                    c_body = "[Withheld comment]"
                comments.append({"author": (c.get("user") or {}).get("login"), "body": c_body})

    commits_resp = _github_api_request(
        "GET",
        f"{base}/repos/{owner}/{repo}/commits",
        token=token,
        params={"sha": default_branch, "per_page": 5},
    )
    recent_commits = []
    if commits_resp.status_code == 200:
        for cm in commits_resp.json()[:5]:
            recent_commits.append(
                {
                    "sha": cm.get("sha"),
                    "message": redact_secrets(((cm.get("commit") or {}).get("message") or "").splitlines()[0])[:160],
                }
            )

    return {
        "base_branch": default_branch,
        "base_commit_sha": base_sha or "0" * 40,
        "issue": issue_data,
        "comments": comments,
        "recent_commits": recent_commits,
    }


def start_issue_investigation(
    db: Session,
    *,
    user: User,
    project_id: int,
    repository_id: int,
    issue_number: int | None,
    goal: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    authorized = authorize_project_repository(
        db, project_id=project_id, repository_id=repository_id, user=user
    )
    repo = authorized.repository
    project = authorized.project
    idem = f"auto:{hashlib.sha256((idempotency_key or f'{project_id}:{repository_id}:{issue_number}:{goal}').encode()).hexdigest()[:32]}"

    existing = (
        db.query(AgentRun)
        .filter(AgentRun.organization_id == project.organization_id, AgentRun.idempotency_key == idem)
        .first()
    )
    if existing is not None:
        return serialize_autonomous_run(db, existing)

    now = datetime.now(timezone.utc)
    run = AgentRun(
        organization_id=project.organization_id,
        project_id=project.id,
        requested_by=user.id,
        goal=f"{AUTONOMOUS_GOAL_PREFIX}{project.id}:{repo.id}:{goal[:200]}",
        status=AgentRunStatus.RUNNING,
        idempotency_key=idem,
        started_at=now,
        result={
            "workflow_state": "REQUESTED",
            "project_id": project.id,
            "repository_id": repo.id,
            "repository_full_name": repo.repository_full_name,
            "issue_number": issue_number,
        },
    )
    db.add(run)
    db.flush()
    _transition_state(db, run, new_state="INVESTIGATING", event_type="autonomous.investigating")

    evidence = _fetch_issue_evidence(
        owner=repo.owner,
        repo=repo.name,
        issue_number=issue_number,
        default_branch=repo.default_branch or "main",
        installation_id=authorized.installation_id,
    )
    issue_title = (evidence.get("issue") or {}).get("title") or goal
    plan = {
        "problem_statement": f"Investigate and resolve: {issue_title}",
        "evidence_references": [
            f"repo:{repo.repository_full_name}@{evidence['base_commit_sha'][:12]}",
            *(
                [f"issue:#{issue_number}"] if issue_number is not None else []
            ),
        ],
        "suspected_root_cause": "Evidence-grounded hypothesis pending patch review.",
        "affected_components": [repo.repository_full_name],
        "files_to_modify": [],
        "proposed_changes": [goal],
        "required_tests": ["Compile / unit tests in isolated GitHub Actions runner"],
        "regression_risks": ["Verify existing tests pass before PR publication."],
        "security_implications": ["Patch undergoes structural, path-traversal, and secret-exposure checks."],
        "complexity": "medium",
    }
    run.execution_plan = plan
    result = dict(run.result or {})
    result.update(
        {
            "base_branch": evidence["base_branch"],
            "base_commit_sha": evidence["base_commit_sha"],
            "evidence": evidence,
            "plan": plan,
        }
    )
    run.result = result
    _transition_state(db, run, new_state="PLAN_READY", event_type="autonomous.plan_ready", payload={"base_commit_sha": evidence["base_commit_sha"]})
    _transition_state(db, run, new_state="AWAITING_EXECUTION_APPROVAL", event_type="autonomous.awaiting_execution_approval")

    approval = AgentApproval(
        agent_run_id=run.id,
        requested_by=user.id,
        action_type="autonomous_execution",
        action_payload={
            "project_id": project.id,
            "repository_id": repo.id,
            "base_commit_sha": evidence["base_commit_sha"],
            "goal": goal[:300],
        },
        status=ApprovalStatus.PENDING,
        expires_at=now + timedelta(hours=24),
    )
    db.add(approval)
    db.add(
        AuditLog(
            organization_id=project.organization_id,
            actor_id=user.id,
            action="autonomous.investigation.created",
            resource_type="agent_run",
            resource_id=str(run.id),
            before_state={"repository": repo.repository_full_name, "issue_number": issue_number},
        )
    )
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def approve_and_generate_patch(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
    approval_id: int,
    diff_text: str,
    target_branch: str,
    pr_title: str,
    pr_body: str,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    require_project_manager(db, project_id, user)
    res = dict(run.result or {})
    authorize_project_repository(db, project_id=project_id, repository_id=int(res["repository_id"]), user=user)

    approval = (
        db.query(AgentApproval)
        .filter(AgentApproval.id == approval_id, AgentApproval.agent_run_id == run.id)
        .first()
    )
    if approval is None or approval.action_type != "autonomous_execution":
        raise ValueError("Execution approval record not found.")
    if approval.status != ApprovalStatus.PENDING:
        raise ValueError(f"Approval is already {approval.status.value}.")
    now = datetime.now(timezone.utc)
    exp = approval.expires_at if approval.expires_at.tzinfo else approval.expires_at.replace(tzinfo=timezone.utc)
    if exp < now:
        approval.status = ApprovalStatus.EXPIRED
        _transition_state(db, run, new_state="EXPIRED", event_type="autonomous.approval_expired")
        db.commit()
        raise ValueError("Execution approval has expired.")

    clean_branch = validate_branch_name(target_branch)
    validated_patch = validate_unified_diff(diff_text)

    approval.status = ApprovalStatus.APPROVED
    approval.approver_id = user.id
    approval.decided_at = now

    _transition_state(db, run, new_state="PATCH_GENERATING", event_type="autonomous.patch_generating")
    res = dict(run.result or {})

    artifact = AgentArtifact(
        agent_run_id=run.id,
        project_id=project_id,
        created_by=user.id,
        name=f"patch-{validated_patch['patch_sha256'][:12]}.diff",
        artifact_type="unified_diff",
        storage_path=f"sha256:{validated_patch['patch_sha256']}",
        mime_type="text/x-diff",
    )
    db.add(artifact)
    db.flush()

    res.update(
        {
            "target_branch": clean_branch,
            "pr_title": pr_title.strip()[:200],
            "pr_body": pr_body.strip()[:4000],
            "patch_diff": validated_patch["diff"],
            "patch_sha256": validated_patch["patch_sha256"],
            "modified_files": validated_patch["files"],
            "patch_artifact_id": artifact.id,
        }
    )
    run.result = res
    _transition_state(
        db,
        run,
        new_state="PATCH_READY",
        event_type="autonomous.patch_ready",
        payload={"patch_sha256": validated_patch["patch_sha256"], "files": validated_patch["files"]},
    )
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def dispatch_isolated_validation(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    require_project_manager(db, project_id, user)
    res = dict(run.result or {})
    authorized = authorize_project_repository(db, project_id=project_id, repository_id=int(res["repository_id"]), user=user)

    current_state = str(res.get("workflow_state") or "")
    if current_state in {"VALIDATION_PENDING", "VALIDATING"}:
        return serialize_autonomous_run(db, run)
    if current_state != "PATCH_READY":
        raise ValueError(f"Cannot dispatch validation from state {current_state}.")

    repo = authorized.repository
    token = create_installation_access_token(authorized.installation_id)
    base = settings.GITHUB_API_BASE_URL.rstrip("/")
    patch_b64 = base64.b64encode(str(res["patch_diff"]).encode("utf-8")).decode("ascii")
    dispatch_resp = _github_api_request(
        "POST",
        f"{base}/repos/{repo.owner}/{repo.name}/actions/workflows/pagetrail-isolated-validate.yml/dispatches",
        token=token,
        json_body={
            "ref": res.get("base_branch") or repo.default_branch or "main",
            "inputs": {
                "run_id": str(run.id),
                "base_commit_sha": str(res["base_commit_sha"]),
                "patch_sha256": str(res["patch_sha256"]),
                "patch_b64": patch_b64,
            },
        },
    )
    res["validation_dispatch_status"] = dispatch_resp.status_code
    run.result = res
    _transition_state(
        db,
        run,
        new_state="VALIDATION_PENDING",
        event_type="autonomous.validation_dispatched",
        payload={"github_status": dispatch_resp.status_code},
    )
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def record_validation_result(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
    passed: bool,
    tests: list[dict[str, Any]],
    summary: str,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    require_project_manager(db, project_id, user)
    res = dict(run.result or {})
    res["validation_result"] = {
        "passed": bool(passed),
        "tests": tests[:50],
        "summary": redact_secrets(summary)[:2000],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    run.result = res

    if not passed:
        _transition_state(db, run, new_state="VALIDATION_FAILED", event_type="autonomous.validation_failed")
        db.commit()
        db.refresh(run)
        return serialize_autonomous_run(db, run)

    _transition_state(
        db,
        run,
        new_state="AWAITING_PUBLICATION_APPROVAL",
        event_type="autonomous.awaiting_publication_approval",
    )
    now = datetime.now(timezone.utc)
    pub_approval = AgentApproval(
        agent_run_id=run.id,
        requested_by=user.id,
        action_type="autonomous_publication",
        action_payload={
            "user_id": user.id,
            "organization_id": run.organization_id,
            "project_id": project_id,
            "repository_id": res["repository_id"],
            "base_branch": res["base_branch"],
            "base_commit_sha": res["base_commit_sha"],
            "target_branch": res["target_branch"],
            "patch_sha256": res["patch_sha256"],
            "files": res["modified_files"],
            "test_passed": True,
            "pr_title": res["pr_title"],
            "pr_body": res["pr_body"],
        },
        status=ApprovalStatus.PENDING,
        expires_at=now + timedelta(hours=24),
    )
    db.add(pub_approval)
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def approve_and_publish_pr(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
    approval_id: int,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    require_project_manager(db, project_id, user)
    res = dict(run.result or {})
    authorized = authorize_project_repository(db, project_id=project_id, repository_id=int(res["repository_id"]), user=user)

    approval = (
        db.query(AgentApproval)
        .filter(AgentApproval.id == approval_id, AgentApproval.agent_run_id == run.id)
        .first()
    )
    if approval is None or approval.action_type != "autonomous_publication":
        raise ValueError("Publication approval record not found.")
    if approval.status != ApprovalStatus.PENDING:
        raise ValueError(f"Publication approval is already {approval.status.value}.")
    now = datetime.now(timezone.utc)
    exp = approval.expires_at if approval.expires_at.tzinfo else approval.expires_at.replace(tzinfo=timezone.utc)
    if exp < now:
        approval.status = ApprovalStatus.EXPIRED
        _transition_state(db, run, new_state="EXPIRED", event_type="autonomous.publication_approval_expired")
        db.commit()
        raise ValueError("Publication approval has expired.")

    payload = dict(approval.action_payload or {})
    if payload.get("patch_sha256") != res.get("patch_sha256") or not payload.get("test_passed"):
        raise ValueError("Approval payload integrity check failed: patch digest or test status mismatch.")
    target_branch = validate_branch_name(str(payload.get("target_branch") or ""))

    repo = authorized.repository
    token = create_installation_access_token(authorized.installation_id)
    base = settings.GITHUB_API_BASE_URL.rstrip("/")

    # Verify base commit is unchanged before publishing
    ref_resp = _github_api_request(
        "GET",
        f"{base}/repos/{repo.owner}/{repo.name}/git/ref/heads/{res['base_branch']}",
        token=token,
    )
    if ref_resp.status_code == 200:
        current_head = (ref_resp.json().get("object") or {}).get("sha")
        if current_head and current_head != res.get("base_commit_sha"):
            raise ValueError("Base branch HEAD changed since patch approval; re-validation required.")

    approval.status = ApprovalStatus.APPROVED
    approval.approver_id = user.id
    approval.decided_at = now
    _transition_state(db, run, new_state="PUBLISHING", event_type="autonomous.publishing")
    res = dict(run.result or {})

    # Dispatch trusted publisher workflow (which creates branch + applies approved digest + opens PR)
    patch_b64 = base64.b64encode(str(res["patch_diff"]).encode("utf-8")).decode("ascii")
    pub_resp = _github_api_request(
        "POST",
        f"{base}/repos/{repo.owner}/{repo.name}/actions/workflows/pagetrail-trusted-publish.yml/dispatches",
        token=token,
        json_body={
            "ref": str(res["base_branch"]),
            "inputs": {
                "run_id": str(run.id),
                "base_branch": str(res["base_branch"]),
                "base_commit_sha": str(res["base_commit_sha"]),
                "target_branch": target_branch,
                "patch_sha256": str(res["patch_sha256"]),
                "patch_b64": patch_b64,
                "pr_title": str(res["pr_title"]),
                "pr_body": str(res["pr_body"]),
            },
        },
    )
    if pub_resp.status_code not in {200, 201, 204}:
        _transition_state(db, run, new_state="FAILED", event_type="autonomous.publish_failed", payload={"status": pub_resp.status_code})
        db.commit()
        raise ValueError(f"GitHub trusted publisher dispatch failed ({pub_resp.status_code}).")

    # Check if PR exists on GitHub yet
    pr_list = _github_api_request(
        "GET",
        f"{base}/repos/{repo.owner}/{repo.name}/pulls",
        token=token,
        params={"head": f"{repo.owner}:{target_branch}", "state": "open"},
    )
    pr_info = (pr_list.json() or [None])[0] if pr_list.status_code == 200 else None
    if isinstance(pr_info, dict):
        res["pull_request"] = {
            "number": pr_info.get("number"),
            "html_url": pr_info.get("html_url"),
            "head_sha": (pr_info.get("head") or {}).get("sha"),
            "state": pr_info.get("state"),
        }
    else:
        res["pull_request"] = {"target_branch": target_branch, "status": "dispatched_pending_pr"}

    run.result = res
    _transition_state(db, run, new_state="PULL_REQUEST_CREATED", event_type="autonomous.pr_created", payload=res["pull_request"])
    db.add(
        AuditLog(
            organization_id=run.organization_id,
            actor_id=user.id,
            action="autonomous.publication.approved",
            resource_type="agent_run",
            resource_id=str(run.id),
            before_state={"patch_sha256": res["patch_sha256"], "target_branch": target_branch},
        )
    )
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def check_pr_ci_status(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    get_project(db, project_id, user)
    res = dict(run.result or {})
    authorized = authorize_project_repository(db, project_id=project_id, repository_id=int(res["repository_id"]), user=user)
    repo = authorized.repository
    token = create_installation_access_token(authorized.installation_id)
    base = settings.GITHUB_API_BASE_URL.rstrip("/")

    head_sha = ((res.get("pull_request") or {}).get("head_sha")) or res.get("base_commit_sha")
    checks_resp = _github_api_request(
        "GET",
        f"{base}/repos/{repo.owner}/{repo.name}/commits/{head_sha}/check-runs",
        token=token,
    )
    check_runs = (checks_resp.json().get("check_runs") or []) if checks_resp.status_code == 200 else []
    failed_checks = [c.get("name") for c in check_runs if c.get("conclusion") in {"failure", "timed_out", "cancelled"}]
    pending_checks = [c.get("name") for c in check_runs if c.get("status") != "completed"]

    res["ci_status"] = {
        "head_sha": head_sha,
        "total_checks": len(check_runs),
        "failed_checks": failed_checks,
        "pending_checks": pending_checks,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    run.result = res
    if failed_checks:
        _transition_state(db, run, new_state="CI_FAILED", event_type="autonomous.ci_failed", payload={"failed": failed_checks})
    elif pending_checks:
        _transition_state(db, run, new_state="CI_RUNNING", event_type="autonomous.ci_running", payload={"pending": pending_checks})
    else:
        _transition_state(db, run, new_state="COMPLETED", event_type="autonomous.completed")
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def cancel_autonomous_run(
    db: Session,
    *,
    user: User,
    project_id: int,
    run_id: int,
) -> dict[str, Any]:
    run = db.query(AgentRun).filter(AgentRun.id == run_id, AgentRun.project_id == project_id).first()
    if run is None:
        raise ValueError("Autonomous engineering run not found.")
    require_project_manager(db, project_id, user)
    for ap in db.query(AgentApproval).filter(AgentApproval.agent_run_id == run.id, AgentApproval.status == ApprovalStatus.PENDING).all():
        ap.status = ApprovalStatus.EXPIRED
    _transition_state(db, run, new_state="CANCELLED", event_type="autonomous.cancelled", payload={"cancelled_by": user.id})
    db.commit()
    db.refresh(run)
    return serialize_autonomous_run(db, run)


def serialize_autonomous_run(db: Session, run: AgentRun) -> dict[str, Any]:
    approvals = (
        db.query(AgentApproval)
        .filter(AgentApproval.agent_run_id == run.id)
        .order_by(AgentApproval.id.asc())
        .all()
    )
    events = (
        db.query(AgentEvent)
        .filter(AgentEvent.agent_run_id == run.id)
        .order_by(AgentEvent.sequence_number.asc())
        .all()
    )
    now = datetime.now(timezone.utc)
    serialized_approvals = []
    for ap in approvals:
        exp = ap.expires_at
        is_expired = False
        if exp is not None:
            exp_utc = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
            is_expired = exp_utc < now
        serialized_approvals.append(
            {
                "id": ap.id,
                "action_type": ap.action_type,
                "status": "expired" if (ap.status == ApprovalStatus.PENDING and is_expired) else ap.status.value,
                "expires_at": ap.expires_at.isoformat() if ap.expires_at else None,
                "decided_at": ap.decided_at.isoformat() if ap.decided_at else None,
            }
        )
    res = dict(run.result or {})
    return {
        "run_id": run.id,
        "project_id": run.project_id,
        "workflow_state": res.get("workflow_state", "REQUESTED"),
        "repository_id": res.get("repository_id"),
        "repository_full_name": res.get("repository_full_name"),
        "issue_number": res.get("issue_number"),
        "base_branch": res.get("base_branch"),
        "base_commit_sha": res.get("base_commit_sha"),
        "target_branch": res.get("target_branch"),
        "plan": res.get("plan"),
        "evidence": res.get("evidence"),
        "patch_diff": res.get("patch_diff"),
        "patch_sha256": res.get("patch_sha256"),
        "modified_files": res.get("modified_files", []),
        "validation_result": res.get("validation_result"),
        "pull_request": res.get("pull_request"),
        "ci_status": res.get("ci_status"),
        "approvals": serialized_approvals,
        "events": [
            {
                "sequence": ev.sequence_number,
                "event_type": ev.event_type,
                "payload": ev.event_payload,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ],
    }


def list_autonomous_runs(db: Session, *, project_id: int, user: User) -> list[dict[str, Any]]:
    get_project(db, project_id, user)
    rows = (
        db.query(AgentRun)
        .filter(
            AgentRun.project_id == project_id,
            AgentRun.goal.like(f"{AUTONOMOUS_GOAL_PREFIX}%"),
        )
        .order_by(AgentRun.id.desc())
        .limit(20)
        .all()
    )
    return [serialize_autonomous_run(db, r) for r in rows]

