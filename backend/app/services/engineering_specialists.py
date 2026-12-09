import io
import json
import logging
import re
import zipfile
from typing import Any

import httpx

from app.core.config import settings
from app.services.github_integration import (
    GitHubAPIError,
    _github_headers,
    create_installation_access_token,
)
from app.services.github_sync import GitHubSyncError
from app.services.guardrails import contains_jailbreak
from app.services.repository_tools import redact_secrets


logger = logging.getLogger(__name__)
_HTTP_TIMEOUT_SECONDS = 8.0
_JSON_RESPONSE_LIMIT = 512 * 1024
_LOG_RESPONSE_LIMIT = 512 * 1024
_LOG_TEXT_LIMIT = 32 * 1024
_PR_FILE_LIMIT = 20
_PR_PATCH_LIMIT = 80_000
_ISSUE_COMMENT_LIMIT = 10
_CI_RUN_LIMIT = 5
_CI_JOB_LIMIT = 10
_CI_LOG_LIMIT = 2


def classify_workflow(message: str) -> str:
    lowered = message.lower()
    if any(
        term in lowered
        for term in (
            "ci investigation",
            "ci failure",
            "ci failing",
            "ci status",
            "check ci",
            "investigate ci",
            "failed build",
            "build failure",
            "build status",
            "workflow run",
            "actions run",
            "pipeline failure",
            "job failed",
        )
    ):
        return "ci_investigation"
    if any(
        term in lowered
        for term in ("triage issue", "issue triage", "github issue", "issue #", "issue number")
    ):
        return "issue_triage"
    if any(
        term in lowered
        for term in ("code review", "review this pr", "review pr", "review pull request", "pull request review")
    ):
        return "code_review"
    return "general"


def _extract_number(message: str, workflow: str) -> int | None:
    if workflow == "code_review":
        pattern = r"\b(?:pull\s*request|pr)\s*#?\s*(\d+)\b"
    elif workflow == "issue_triage":
        pattern = r"\bissue\s*#?\s*(\d+)\b"
    elif workflow == "ci_investigation":
        pattern = r"\b(?:workflow\s*)?run\s*#?\s*(\d+)\b"
    else:
        return None

    match = re.search(pattern, message, flags=re.IGNORECASE)
    if match is None and workflow in {"code_review", "issue_triage"}:
        match = re.search(r"#\s*(\d+)\b", message)
    return int(match.group(1)) if match else None


def _github_error(response: httpx.Response) -> GitHubSyncError:
    status = response.status_code
    if status == 401:
        return GitHubSyncError("GitHub installation token was rejected or expired.", status_code=502)
    if status == 403:
        if response.headers.get("X-RateLimit-Remaining") == "0" or response.headers.get("Retry-After"):
            return GitHubSyncError("GitHub API rate limit exceeded. Please retry later.", status_code=429)
        return GitHubSyncError("GitHub App lacks permission to access this repository.", status_code=403)
    if status == 404:
        return GitHubSyncError("GitHub resource was not found or is no longer accessible.", status_code=404)
    if status == 422:
        return GitHubSyncError("GitHub rejected the read-only request.", status_code=422)
    if status == 429:
        return GitHubSyncError("GitHub API rate limit exceeded. Please retry later.", status_code=429)
    if status >= 500:
        return GitHubSyncError(f"GitHub API returned server error HTTP {status}.", status_code=502)
    return GitHubSyncError(f"GitHub API returned HTTP {status}.", status_code=502)


def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    content_length = response.headers.get("Content-Length")
    if content_length and content_length.isdigit() and int(content_length) > max_bytes:
        raise GitHubSyncError("GitHub response exceeded the assistant read limit.", status_code=502)
    body = bytearray()
    for chunk in response.iter_bytes():
        if len(body) + len(chunk) > max_bytes:
            raise GitHubSyncError("GitHub response exceeded the assistant read limit.", status_code=502)
        body.extend(chunk)
    return bytes(body)


def _get_json(
    client: httpx.Client,
    url: str,
    token: str,
    *,
    params: dict[str, Any] | None = None,
    max_bytes: int = _JSON_RESPONSE_LIMIT,
) -> Any:
    try:
        with client.stream(
            "GET",
            url,
            params=params,
            headers=_github_headers(token),
        ) as response:
            if response.status_code >= 400:
                raise _github_error(response)
            body = _read_limited(response, max_bytes)
    except httpx.TimeoutException as exc:
        raise GitHubSyncError("GitHub API request timed out.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise GitHubSyncError("Unable to reach GitHub API.", status_code=502) from exc

    try:
        return json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise GitHubSyncError("GitHub API returned malformed JSON.", status_code=502) from exc


def _get_log_text(client: httpx.Client, url: str, token: str) -> str:
    try:
        with client.stream(
            "GET",
            url,
            headers=_github_headers(token),
            follow_redirects=True,
        ) as response:
            if response.status_code >= 400:
                raise _github_error(response)
            body = _read_limited(response, _LOG_RESPONSE_LIMIT)
    except httpx.TimeoutException as exc:
        raise GitHubSyncError("GitHub job log request timed out.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise GitHubSyncError("Unable to retrieve GitHub job logs.", status_code=502) from exc

    if body.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                log_parts: list[str] = []
                total = 0
                for item in archive.infolist():
                    if item.is_dir() or not item.filename.lower().endswith(".txt"):
                        continue
                    remaining = _LOG_TEXT_LIMIT - total
                    if remaining <= 0:
                        continue
                    with archive.open(item) as stream:
                        content = stream.read(remaining)
                    log_parts.append(content.decode("utf-8", errors="replace"))
                    total += len(content)
                return "\n".join(log_parts)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            raise GitHubSyncError("GitHub returned an invalid job log archive.", status_code=502) from exc

    return body.decode("utf-8", errors="replace")[:_LOG_TEXT_LIMIT]


def _safe_external_text(value: Any, *, limit: int) -> str:
    if not isinstance(value, str) or not value:
        return ""
    return redact_secrets(value[:limit])


def _screen_evidence(evidence: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    serialized = json.dumps(evidence, ensure_ascii=False)
    if contains_jailbreak(serialized):
        logger.warning("Withheld suspicious GitHub evidence from assistant context")
        return {"withheld": True}, True
    return evidence, False


def _repository(context: dict[str, Any]) -> tuple[dict[str, Any], str]:
    repository = context.get("repository")
    if not isinstance(repository, dict):
        raise ValueError("A linked repository context is required for this workflow.")
    owner = repository.get("owner")
    name = repository.get("name")
    installation_id = repository.get("installation_id")
    if (
        not isinstance(owner, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner)
        or not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)
        or isinstance(installation_id, bool)
        or not isinstance(installation_id, int)
        or installation_id < 1
    ):
        raise ValueError("The linked repository context is invalid.")
    full_name = f"{owner}/{name}"
    if str(repository.get("full_name") or "").casefold() != full_name.casefold():
        raise ValueError("The linked repository context is inconsistent.")
    repository = {**repository, "full_name": full_name}
    base_url = settings.GITHUB_API_BASE_URL.rstrip("/")
    return repository, f"{base_url}/repos/{owner}/{name}"


def _review_pull_request(
    client: httpx.Client,
    token: str,
    base: str,
    repository: dict[str, Any],
    pull_number: int | None,
) -> dict[str, Any]:
    if pull_number is None:
        return {
            "workflow": "code_review",
            "message": "Include a pull request number, for example: review PR #42.",
            "sources": [],
        }

    pull = _get_json(client, f"{base}/pulls/{pull_number}", token)
    if not isinstance(pull, dict) or pull.get("number") != pull_number:
        raise GitHubSyncError("GitHub returned an invalid pull request response.", status_code=502)

    files = _get_json(
        client,
        f"{base}/pulls/{pull_number}/files",
        token,
        params={"per_page": _PR_FILE_LIMIT},
        max_bytes=_JSON_RESPONSE_LIMIT,
    )
    if not isinstance(files, list):
        raise GitHubSyncError("GitHub returned an invalid pull request file list.", status_code=502)

    remaining_patch_chars = _PR_PATCH_LIMIT
    changed_files = []
    for item in files[:_PR_FILE_LIMIT]:
        if not isinstance(item, dict):
            continue
        patch = _safe_external_text(item.get("patch"), limit=min(12_000, remaining_patch_chars))
        if patch:
            remaining_patch_chars -= len(patch)
        changed_files.append(
            {
                "path": _safe_external_text(item.get("filename"), limit=500),
                "status": _safe_external_text(item.get("status"), limit=40),
                "additions": item.get("additions"),
                "deletions": item.get("deletions"),
                "patch": patch,
            }
        )

    evidence = {
        "workflow": "code_review",
        "repository": repository["full_name"],
        "pull_request": {
            "number": pull_number,
            "title": _safe_external_text(pull.get("title"), limit=500),
            "body": _safe_external_text(pull.get("body"), limit=4_000),
            "state": pull.get("state"),
            "draft": bool(pull.get("draft")),
            "base_branch": _safe_external_text((pull.get("base") or {}).get("ref"), limit=255),
            "head_branch": _safe_external_text((pull.get("head") or {}).get("ref"), limit=255),
            "url": f"https://github.com/{repository['full_name']}/pull/{pull_number}",
        },
        "changed_files": changed_files,
        "files_truncated": len(files) >= _PR_FILE_LIMIT,
    }
    screened, withheld = _screen_evidence(evidence)
    sources = [{"label": f"PR #{pull_number}", "url": evidence["pull_request"]["url"]}]
    if withheld:
        screened["workflow"] = "code_review"
        screened["message"] = "Some pull request content was withheld because it contained suspicious instructions."
        screened["sources"] = sources
    else:
        screened["sources"] = sources
    return screened


def _investigate_ci(
    client: httpx.Client,
    token: str,
    base: str,
    repository: dict[str, Any],
    query: str,
    run_number: int | None,
) -> dict[str, Any]:
    if run_number is not None:
        runs_payload = _get_json(client, f"{base}/actions/runs/{run_number}", token)
        runs = [runs_payload] if isinstance(runs_payload, dict) else []
    else:
        runs_payload = _get_json(
            client,
            f"{base}/actions/runs",
            token,
            params={"per_page": 10},
        )
        runs = runs_payload.get("workflow_runs", []) if isinstance(runs_payload, dict) else []

    if not isinstance(runs, list):
        raise GitHubSyncError("GitHub returned an invalid workflow run list.", status_code=502)
    if run_number is None:
        runs = [
            run for run in runs
            if isinstance(run, dict)
            and (run.get("conclusion") in {"failure", "timed_out", "cancelled"} or run.get("status") == "in_progress")
        ]
    selected_runs = [run for run in runs[:_CI_RUN_LIMIT] if isinstance(run, dict)]
    if not selected_runs:
        return {
            "workflow": "ci_investigation",
            "message": "No recent failed or in-progress workflow runs were returned by GitHub.",
            "sources": [],
        }

    run_evidence = []
    log_texts = []
    sources = []
    fetched_log_count = 0
    failed_job_count = 0
    for run in selected_runs:
        run_id = run.get("id")
        if isinstance(run_id, bool) or not isinstance(run_id, int):
            continue
        jobs_payload = _get_json(
            client,
            f"{base}/actions/runs/{run_id}/jobs",
            token,
            params={"per_page": _CI_JOB_LIMIT},
        )
        jobs = jobs_payload.get("jobs", []) if isinstance(jobs_payload, dict) else []
        job_evidence = []
        for job in jobs[:_CI_JOB_LIMIT] if isinstance(jobs, list) else []:
            if not isinstance(job, dict):
                continue
            steps = [
                {
                    "name": _safe_external_text(step.get("name"), limit=200),
                    "conclusion": step.get("conclusion"),
                }
                for step in (job.get("steps") or [])[:20]
                if isinstance(step, dict)
            ]
            job_evidence.append(
                {
                    "name": _safe_external_text(job.get("name"), limit=200),
                    "conclusion": job.get("conclusion"),
                    "steps": steps,
                }
            )
            job_id = job.get("id")
            if (
                job.get("conclusion") == "failure"
                and isinstance(job_id, int)
                and not isinstance(job_id, bool)
            ):
                failed_job_count += 1
                if fetched_log_count < _CI_LOG_LIMIT:
                    log_url = f"{settings.GITHUB_API_BASE_URL.rstrip('/')}/repos/{repository['owner']}/{repository['name']}/actions/jobs/{job_id}/logs"
                    log_text = _get_log_text(client, log_url, token)
                    if log_text:
                        log_texts.append(_safe_external_text(log_text, limit=_LOG_TEXT_LIMIT))
                    fetched_log_count += 1

        run_url = f"https://github.com/{repository['full_name']}/actions/runs/{run_id}"
        sources.append({"label": f"Workflow run {run_id}", "url": run_url})
        run_evidence.append(
            {
                "id": run_id,
                "name": _safe_external_text(run.get("name"), limit=200),
                "event": run.get("event"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "head_branch": _safe_external_text(run.get("head_branch"), limit=255),
                "head_sha": _safe_external_text(run.get("head_sha"), limit=64),
                "created_at": run.get("created_at"),
                "url": run_url,
                "jobs": job_evidence,
            }
        )

    evidence = {
        "workflow": "ci_investigation",
        "repository": repository["full_name"],
        "runs": run_evidence,
        "log_excerpts": log_texts[:_CI_RUN_LIMIT],
        "logs_truncated": failed_job_count > fetched_log_count,
        "requested_run": run_number,
        "question": query[:1_000],
    }
    screened, withheld = _screen_evidence(evidence)
    if withheld:
        screened["workflow"] = "ci_investigation"
        screened["message"] = "Some workflow evidence was withheld because it contained suspicious instructions."
    screened["sources"] = sources
    return screened


def _triage_issues(
    client: httpx.Client,
    token: str,
    base: str,
    repository: dict[str, Any],
    issue_number: int | None,
) -> dict[str, Any]:
    if issue_number is None:
        items = _get_json(
            client,
            f"{base}/issues",
            token,
            params={"state": "open", "per_page": 20, "sort": "updated", "direction": "desc"},
        )
        if not isinstance(items, list):
            raise GitHubSyncError("GitHub returned an invalid issue list.", status_code=502)
        issues = [
            item for item in items
            if isinstance(item, dict) and "pull_request" not in item
        ][:20]
        evidence = {
            "workflow": "issue_triage",
            "repository": repository["full_name"],
            "open_issues": [
                {
                    "number": item.get("number"),
                    "title": _safe_external_text(item.get("title"), limit=500),
                    "body": _safe_external_text(item.get("body"), limit=2_000),
                    "labels": [
                        _safe_external_text((label or {}).get("name"), limit=100)
                        for label in (item.get("labels") or [])[:10]
                        if isinstance(label, dict)
                    ],
                    "updated_at": item.get("updated_at"),
                    "url": f"https://github.com/{repository['full_name']}/issues/{item.get('number')}",
                }
                for item in issues
            ],
        }
        screened, withheld = _screen_evidence(evidence)
        screened["message"] = (
            "Issue content was withheld because it contained suspicious instructions."
            if withheld
            else "Triage the returned open issues using only the supplied evidence; do not imply that priorities or assignments were changed."
        )
        screened["sources"] = [
            {"label": f"Issue #{item.get('number')}", "url": f"https://github.com/{repository['full_name']}/issues/{item.get('number')}"}
            for item in issues
        ]
        return screened

    issue = _get_json(client, f"{base}/issues/{issue_number}", token)
    if not isinstance(issue, dict) or issue.get("number") != issue_number:
        raise GitHubSyncError("GitHub returned an invalid issue response.", status_code=502)
    if "pull_request" in issue:
        raise GitHubSyncError("That number refers to a pull request, not an issue.", status_code=422)
    comments = _get_json(
        client,
        f"{base}/issues/{issue_number}/comments",
        token,
        params={"per_page": _ISSUE_COMMENT_LIMIT},
    )
    if not isinstance(comments, list):
        raise GitHubSyncError("GitHub returned an invalid issue comment list.", status_code=502)

    evidence = {
        "workflow": "issue_triage",
        "repository": repository["full_name"],
        "issue": {
            "number": issue_number,
            "title": _safe_external_text(issue.get("title"), limit=500),
            "body": _safe_external_text(issue.get("body"), limit=4_000),
            "state": issue.get("state"),
            "labels": [
                _safe_external_text((label or {}).get("name"), limit=100)
                for label in (issue.get("labels") or [])[:10]
                if isinstance(label, dict)
            ],
            "assignees": [
                _safe_external_text((assignee or {}).get("login"), limit=100)
                for assignee in (issue.get("assignees") or [])[:10]
                if isinstance(assignee, dict)
            ],
            "updated_at": issue.get("updated_at"),
            "url": f"https://github.com/{repository['full_name']}/issues/{issue_number}",
        },
        "comments": [
            {
                "body": _safe_external_text(comment.get("body"), limit=1_000),
                "created_at": comment.get("created_at"),
            }
            for comment in comments[:_ISSUE_COMMENT_LIMIT]
            if isinstance(comment, dict)
        ],
        "comments_truncated": len(comments) >= _ISSUE_COMMENT_LIMIT,
    }
    screened, withheld = _screen_evidence(evidence)
    sources = [{"label": f"Issue #{issue_number}", "url": evidence["issue"]["url"]}]
    if withheld:
        screened["workflow"] = "issue_triage"
        screened["message"] = "Issue content was withheld because it contained suspicious instructions."
    else:
        screened["message"] = "Triage the issue using only the supplied evidence; do not imply that priorities or assignments were changed."
    screened["sources"] = sources
    return screened


def run_specialist(
    workflow: str,
    query: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    repository, base = _repository(context)
    number = _extract_number(query, workflow)
    if workflow == "code_review" and number is None:
        return {
            "workflow": "code_review",
            "message": "Include a pull request number, for example: review PR #42.",
            "sources": [],
        }

    try:
        token = create_installation_access_token(repository["installation_id"])
    except GitHubAPIError as exc:
        raise GitHubSyncError(str(exc), status_code=503) from exc

    try:
        with httpx.Client(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=True) as client:
            if workflow == "code_review":
                return _review_pull_request(client, token, base, repository, number)
            if workflow == "ci_investigation":
                return _investigate_ci(client, token, base, repository, query, number)
            if workflow == "issue_triage":
                return _triage_issues(client, token, base, repository, number)
    except httpx.TimeoutException as exc:
        raise GitHubSyncError("GitHub API request timed out.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise GitHubSyncError("Unable to reach GitHub API.", status_code=502) from exc

    raise ValueError(f"Unsupported read-only workflow: {workflow}")


_FILE_CONTENT_LIMIT = 64 * 1024


def _with_github_client(context: dict[str, Any], fn):
    repository, base = _repository(context)
    try:
        token = create_installation_access_token(repository["installation_id"])
    except GitHubAPIError as exc:
        raise GitHubSyncError(str(exc), status_code=503) from exc

    try:
        with httpx.Client(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=True) as client:
            return fn(client, token, base, repository)
    except GitHubSyncError:
        raise
    except httpx.TimeoutException as exc:
        raise GitHubSyncError("GitHub API request timed out.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise GitHubSyncError("Unable to reach GitHub API.", status_code=502) from exc


def fetch_repository_metadata(context: dict[str, Any]) -> dict[str, Any]:
    def _run(client: httpx.Client, token: str, base: str, repository: dict[str, Any]) -> dict[str, Any]:
        repo_data = _get_json(client, base, token)
        if not isinstance(repo_data, dict):
            raise GitHubSyncError("GitHub returned invalid repository metadata.", status_code=502)
        default_branch = _safe_external_text(
            repo_data.get("default_branch") or repository.get("default_branch") or "main",
            limit=255,
        )
        commits = _get_json(
            client,
            f"{base}/commits",
            token,
            params={"sha": default_branch, "per_page": 1},
        )
        latest_commit = None
        if isinstance(commits, list) and commits and isinstance(commits[0], dict):
            c = commits[0]
            commit_obj = c.get("commit") or {}
            author_obj = commit_obj.get("author") or {}
            latest_commit = {
                "sha": _safe_external_text(c.get("sha"), limit=64),
                "message": _safe_external_text(commit_obj.get("message"), limit=500),
                "date": author_obj.get("date"),
                "url": f"https://github.com/{repository['full_name']}/commit/{c.get('sha')}",
            }
        repo_url = f"https://github.com/{repository['full_name']}"
        evidence = {
            "source": "live_github_api",
            "repository": repository["full_name"],
            "owner": repository["owner"],
            "name": repository["name"],
            "default_branch": default_branch,
            "description": _safe_external_text(repo_data.get("description"), limit=500),
            "latest_commit": latest_commit,
            "url": repo_url,
            "sources": [{"type": "repository", "label": repository["full_name"], "url": repo_url}],
        }
        screened, withheld = _screen_evidence(evidence)
        if withheld:
            return {
                "withheld": True,
                "message": "Repository metadata contained suspicious instructions and was withheld.",
                "sources": evidence["sources"],
            }
        return screened

    return _with_github_client(context, _run)


def fetch_repository_file(context: dict[str, Any], path: str) -> dict[str, Any]:
    import base64
    from urllib.parse import quote

    clean_path = (path or "").strip().lstrip("/")
    if not clean_path or "\x00" in clean_path or ".." in clean_path.split("/"):
        raise ValueError("Invalid repository file path.")

    def _run(client: httpx.Client, token: str, base: str, repository: dict[str, Any]) -> dict[str, Any]:
        encoded_path = "/".join(quote(part, safe="") for part in clean_path.split("/"))
        try:
            payload = _get_json(client, f"{base}/contents/{encoded_path}", token)
        except GitHubSyncError as exc:
            if exc.status_code == 404 and clean_path.lower() in {"readme", "readme.md"}:
                payload = _get_json(client, f"{base}/readme", token)
            else:
                raise

        if isinstance(payload, list):
            entries = [
                {
                    "name": _safe_external_text(item.get("name"), limit=255),
                    "path": _safe_external_text(item.get("path"), limit=500),
                    "type": item.get("type"),
                }
                for item in payload[:50]
                if isinstance(item, dict)
            ]
            return {
                "source": "live_github_api",
                "repository": repository["full_name"],
                "path": clean_path,
                "type": "directory",
                "entries": entries,
                "sources": [
                    {
                        "type": "repository_file",
                        "label": clean_path,
                        "url": f"https://github.com/{repository['full_name']}/tree/{repository.get('default_branch') or 'main'}/{clean_path}",
                    }
                ],
            }

        if not isinstance(payload, dict):
            raise GitHubSyncError("GitHub returned an invalid file response.", status_code=502)

        raw_content = payload.get("content") or ""
        encoding = payload.get("encoding")
        if encoding == "base64" and isinstance(raw_content, str):
            decoded_bytes = base64.b64decode(raw_content.encode("ascii"), validate=False)
            text = decoded_bytes[:_FILE_CONTENT_LIMIT].decode("utf-8", errors="replace")
            truncated = len(decoded_bytes) > _FILE_CONTENT_LIMIT
        else:
            text = str(raw_content)[:_FILE_CONTENT_LIMIT]
            truncated = len(str(raw_content)) > _FILE_CONTENT_LIMIT

        actual_path = _safe_external_text(payload.get("path") or clean_path, limit=500)
        ref = repository.get("default_branch") or "main"
        file_url = f"https://github.com/{repository['full_name']}/blob/{ref}/{actual_path}"
        evidence = {
            "source": "live_github_api",
            "repository": repository["full_name"],
            "path": actual_path,
            "sha": _safe_external_text(payload.get("sha"), limit=64),
            "truncated": truncated,
            "content": redact_secrets(text),
            "url": file_url,
            "sources": [{"type": "repository_file", "label": actual_path, "url": file_url}],
        }
        screened, withheld = _screen_evidence(evidence)
        if withheld:
            return {
                "withheld": True,
                "path": actual_path,
                "message": "File contents contained suspicious instructions and were withheld.",
                "sources": evidence["sources"],
            }
        return screened

    return _with_github_client(context, _run)


def fetch_pull_requests(
    context: dict[str, Any],
    *,
    pull_number: int | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    def _run(client: httpx.Client, token: str, base: str, repository: dict[str, Any]) -> dict[str, Any]:
        if pull_number is not None:
            return _review_pull_request(client, token, base, repository, pull_number)

        bounded_limit = max(1, min(limit, 10))
        items = _get_json(
            client,
            f"{base}/pulls",
            token,
            params={"state": "all", "sort": "updated", "direction": "desc", "per_page": bounded_limit},
        )
        if not isinstance(items, list):
            raise GitHubSyncError("GitHub returned an invalid pull request list.", status_code=502)

        prs = []
        sources = []
        for item in items[:bounded_limit]:
            if not isinstance(item, dict):
                continue
            num = item.get("number")
            pr_url = f"https://github.com/{repository['full_name']}/pull/{num}"
            prs.append(
                {
                    "number": num,
                    "title": _safe_external_text(item.get("title"), limit=300),
                    "state": item.get("state"),
                    "draft": bool(item.get("draft")),
                    "author": _safe_external_text((item.get("user") or {}).get("login"), limit=100),
                    "base_branch": _safe_external_text((item.get("base") or {}).get("ref"), limit=255),
                    "head_branch": _safe_external_text((item.get("head") or {}).get("ref"), limit=255),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                    "url": pr_url,
                }
            )
            sources.append({"type": "pull_request", "label": f"PR #{num}", "url": pr_url})

        evidence = {
            "source": "live_github_api",
            "repository": repository["full_name"],
            "pull_requests": prs,
            "sources": sources,
        }
        screened, withheld = _screen_evidence(evidence)
        if withheld:
            return {
                "withheld": True,
                "message": "Pull request list contained suspicious instructions and was withheld.",
                "sources": sources,
            }
        return screened

    return _with_github_client(context, _run)


def fetch_recent_commits(context: dict[str, Any], *, limit: int = 10) -> dict[str, Any]:
    def _run(client: httpx.Client, token: str, base: str, repository: dict[str, Any]) -> dict[str, Any]:
        bounded_limit = max(1, min(limit, 20))
        items = _get_json(
            client,
            f"{base}/commits",
            token,
            params={"per_page": bounded_limit},
        )
        if not isinstance(items, list):
            raise GitHubSyncError("GitHub returned an invalid commit list.", status_code=502)

        commits = []
        sources = []
        for item in items[:bounded_limit]:
            if not isinstance(item, dict):
                continue
            sha = _safe_external_text(item.get("sha"), limit=64)
            commit_obj = item.get("commit") or {}
            author_obj = commit_obj.get("author") or {}
            commit_url = f"https://github.com/{repository['full_name']}/commit/{sha}"
            commits.append(
                {
                    "sha": sha,
                    "message": _safe_external_text(commit_obj.get("message"), limit=400),
                    "author": _safe_external_text(author_obj.get("name"), limit=150),
                    "date": author_obj.get("date"),
                    "url": commit_url,
                }
            )
            sources.append({"type": "commit", "label": sha[:7], "commit_sha": sha, "url": commit_url})

        evidence = {
            "source": "live_github_api",
            "repository": repository["full_name"],
            "commits": commits,
            "sources": sources,
        }
        screened, withheld = _screen_evidence(evidence)
        if withheld:
            return {
                "withheld": True,
                "message": "Commit metadata contained suspicious instructions and was withheld.",
                "sources": sources,
            }
        return screened

    return _with_github_client(context, _run)


def fetch_workflow_runs(
    context: dict[str, Any],
    *,
    run_id: int | None = None,
    include_all_runs: bool = False,
) -> dict[str, Any]:
    def _run(client: httpx.Client, token: str, base: str, repository: dict[str, Any]) -> dict[str, Any]:
        result = _investigate_ci(client, token, base, repository, "Check GitHub Actions", run_id)
        if result.get("runs") or run_id is not None or not include_all_runs:
            return result
        # If no failed/in-progress runs were found, still return recent runs so user sees status
        runs_payload = _get_json(client, f"{base}/actions/runs", token, params={"per_page": 5})
        runs = runs_payload.get("workflow_runs", []) if isinstance(runs_payload, dict) else []
        recent = []
        sources = []
        for run in runs[:5] if isinstance(runs, list) else []:
            if not isinstance(run, dict):
                continue
            rid = run.get("id")
            rurl = f"https://github.com/{repository['full_name']}/actions/runs/{rid}"
            recent.append(
                {
                    "id": rid,
                    "name": _safe_external_text(run.get("name"), limit=200),
                    "status": run.get("status"),
                    "conclusion": run.get("conclusion"),
                    "head_branch": _safe_external_text(run.get("head_branch"), limit=255),
                    "created_at": run.get("created_at"),
                    "url": rurl,
                }
            )
            sources.append({"type": "workflow_run", "label": f"Workflow run {rid}", "url": rurl})
        return {
            "source": "live_github_api",
            "repository": repository["full_name"],
            "runs": recent,
            "message": "Recent GitHub Actions workflow runs.",
            "sources": sources,
        }

    return _with_github_client(context, _run)


def fetch_open_issues(context: dict[str, Any], *, issue_number: int | None = None) -> dict[str, Any]:
    return _with_github_client(
        context,
        lambda client, token, base, repository: _triage_issues(client, token, base, repository, issue_number),
    )
