import base64
import binascii
import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.services.github_integration import (
    _github_headers,
    create_installation_access_token_async,
)
from app.services.github_sync import GitHubSyncError
from app.services.scan_deadline import ScanDeadline


MAX_FILES = 40
MAX_FILE_BYTES = 64 * 1024
MAX_TOTAL_BYTES = 500 * 1024
MAX_SKIPPED_PATHS = 200
_MAX_HTTP_REQUESTS = MAX_FILES + 3
_MAX_PARALLEL_FILE_REQUESTS = 5
_SCAN_HTTP_TIMEOUT_SECONDS = 5.0

_EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "build",
    "dist",
    "target",
    "out",
    "coverage",
    "__pycache__",
    ".next",
    ".nuxt",
    "vendor",
}
_EXCLUDED_FILENAMES = {
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pdm.lock",
    "uv.lock",
    "cargo.lock",
    "gemfile.lock",
    "composer.lock",
}
_TEXT_FILENAMES = {"dockerfile", "makefile", "procfile", "gemfile", "justfile"}
_TEXT_EXTENSIONS = {
    ".c",
    ".cc",
    ".cfg",
    ".conf",
    ".cpp",
    ".cs",
    ".css",
    ".go",
    ".h",
    ".hpp",
    ".html",
    ".ini",
    ".java",
    ".js",
    ".jsx",
    ".json",
    ".kt",
    ".md",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".sh",
    ".sql",
    ".swift",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
_SECRET_ASSIGNMENT_RE = re.compile(
    r"""(?ix)
    (?P<prefix>
        (?<![A-Z0-9])
        (?:api[_-]?key|client[_-]?secret|secret(?:[_-]?(?:access[_-]?)?key)?|
        password|passwd|token|access[_-]?token|access[_-]?key|private[_-]?key)
        (?![A-Z0-9])
        \s*[:=]\s*
    )
    (?:
        (?P<quote>["'])(?:\\.|(?!(?P=quote))[^\r\n])*(?P=quote)
        |
        [^\s,;#]+
    )
    """
)
_SECRET_TOKEN_RES = (
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_SENSITIVE_FILENAME_RE = re.compile(
    r"(?i)(?:^|[_.-])(?:secret|credentials?|token|api[_-]?key|private[_-]?key)(?:$|[_.-])"
)
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]+=*")
_URL_CREDENTIAL_RE = re.compile(r"(://[^:/@\s]+:)[^@\s]+(@)")
_REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class RepositoryFile:
    path: str
    content: str
    size_bytes: int


@dataclass(frozen=True)
class RepositorySnapshot:
    repository_id: int
    repository: str
    repository_url: str
    default_branch: str
    commit_sha: str
    primary_language: str | None
    files: tuple[RepositoryFile, ...]
    skipped: tuple[dict[str, str], ...]
    skipped_count: int
    retrieved_bytes: int
    tree_truncated: bool
    directory_structure: tuple[str, ...]


def redact_secrets(content: str) -> str:
    redacted = _PRIVATE_KEY_RE.sub(_REDACTED, content)
    redacted = _SECRET_ASSIGNMENT_RE.sub(
        lambda match: (
            f"{match.group('prefix')}{match.group('quote')}{_REDACTED}{match.group('quote')}"
            if match.group("quote")
            else f"{match.group('prefix')}{_REDACTED}"
        ),
        redacted,
    )
    redacted = _BEARER_RE.sub(rf"\1{_REDACTED}", redacted)
    redacted = _URL_CREDENTIAL_RE.sub(rf"\1{_REDACTED}\2", redacted)
    for pattern in _SECRET_TOKEN_RES:
        redacted = pattern.sub(_REDACTED, redacted)
    return redacted


def _skip_reason(path: str) -> str | None:
    candidate = PurePosixPath(path)
    parts = {part.lower() for part in candidate.parts}
    filename = candidate.name.lower()

    if any(part in _EXCLUDED_DIRS for part in parts):
        return "generated_or_dependency_directory"
    if filename in _EXCLUDED_FILENAMES or filename.endswith(".lock"):
        return "lockfile"
    if filename.startswith(".env") or _SENSITIVE_FILENAME_RE.search(filename):
        return "sensitive_file"
    if any(term in parts for term in (".secrets", "credentials", "secrets")):
        return "sensitive_directory"
    if candidate.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}:
        return "sensitive_file"
    if filename.endswith((".min.js", ".min.css", ".map")):
        return "generated_file"
    if filename not in _TEXT_FILENAMES and candidate.suffix.lower() not in _TEXT_EXTENSIONS:
        return "unsupported_or_binary_file"
    return None


def _priority(path: str) -> tuple[int, int, str]:
    normalized = path.lower()
    name = PurePosixPath(normalized).name
    depth = normalized.count("/")
    if name in {"readme.md", "pyproject.toml", "requirements.txt", "package.json", "dockerfile"}:
        return 0, depth, normalized
    if name in {
        "cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "gemfile",
        "composer.json",
        "docker-compose.yml",
        "docker-compose.yaml",
    }:
        return 1, depth, normalized
    if name.startswith(("architecture", "system-design")) or (
        normalized.startswith("docs/") and name.endswith(".md")
    ):
        return 2, depth, normalized
    if name in {"main.py", "app.py", "asgi.py", "wsgi.py", "main.tsx", "main.jsx", "index.tsx", "index.jsx"}:
        return 3, depth, normalized
    if "test" in normalized or "spec" in name:
        return 4, depth, normalized
    if any(part in normalized for part in ("routes/", "routers/", "models/", "services/", "components/")):
        return 5, depth, normalized
    if name in {"tsconfig.json", "vite.config.ts", "next.config.js", "next.config.ts", "pytest.ini"}:
        return 6, depth, normalized
    return 7, depth, normalized


def _tree_entries(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("tree"), list):
        raise GitHubSyncError("GitHub returned an invalid repository tree.", status_code=502)
    return [
        entry
        for entry in payload["tree"]
        if isinstance(entry, dict)
        and entry.get("type") == "blob"
        and isinstance(entry.get("path"), str)
    ]


async def _github_get_async(
    client: httpx.AsyncClient,
    url: str,
    token: str,
    *,
    deadline: ScanDeadline,
    params: dict[str, Any] | None = None,
    max_response_bytes: int,
) -> Any:
    timeout = min(
        float(settings.GITHUB_SYNC_TIMEOUT_SECONDS),
        _SCAN_HTTP_TIMEOUT_SECONDS,
        deadline.work_remaining(),
    )
    try:
        async with asyncio.timeout(deadline.work_remaining()):
            async with client.stream(
                "GET",
                url,
                params=params,
                headers=_github_headers(token),
                timeout=timeout,
            ) as response:
                status_code = response.status_code
                if status_code == 401:
                    raise GitHubSyncError(
                        "GitHub installation token was rejected or expired.",
                        status_code=502,
                    )
                if status_code == 403:
                    rate_limited = (
                        response.headers.get("X-RateLimit-Remaining") == "0"
                        or response.headers.get("Retry-After") is not None
                    )
                    if rate_limited:
                        raise GitHubSyncError(
                            "GitHub API rate limit exceeded. Please retry later.",
                            status_code=429,
                        )
                    raise GitHubSyncError(
                        "GitHub App lacks permission to access this repository.",
                        status_code=403,
                    )
                if status_code == 429:
                    raise GitHubSyncError(
                        "GitHub API rate limit exceeded. Please retry later.",
                        status_code=429,
                    )
                if status_code == 404:
                    raise GitHubSyncError(
                        "GitHub repository was not found or is no longer accessible.",
                        status_code=404,
                    )
                if status_code == 422:
                    raise GitHubSyncError(
                        "GitHub rejected the repository inspection request.",
                        status_code=422,
                    )
                if status_code >= 500:
                    raise GitHubSyncError(
                        f"GitHub API returned server error HTTP {status_code}.",
                        status_code=502,
                    )
                if status_code >= 400:
                    raise GitHubSyncError(
                        f"GitHub API returned HTTP {status_code}.",
                        status_code=502,
                    )

                content_length = response.headers.get("Content-Length")
                if content_length and content_length.isdigit():
                    if int(content_length) > max_response_bytes:
                        raise GitHubSyncError(
                            "GitHub response exceeded the repository scan response limit.",
                            status_code=502,
                        )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > max_response_bytes:
                        raise GitHubSyncError(
                            "GitHub response exceeded the repository scan response limit.",
                            status_code=502,
                        )
                    body.extend(chunk)
    except httpx.TimeoutException as exc:
        raise GitHubSyncError("GitHub API request timed out.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise GitHubSyncError("Unable to reach GitHub API.", status_code=502) from exc

    try:
        return json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise GitHubSyncError("GitHub API returned malformed JSON.", status_code=502) from exc


async def fetch_repository_snapshot(
    *,
    repository_id: int,
    github_repository_id: int,
    owner: str,
    name: str,
    installation_id: int,
    deadline: ScanDeadline,
) -> RepositorySnapshot:
    token = await create_installation_access_token_async(
        installation_id,
        timeout_seconds=deadline.work_remaining(),
    )
    api_base = settings.GITHUB_API_BASE_URL.rstrip("/")
    repo_path = f"{quote(owner, safe='')}/{quote(name, safe='')}"
    expected_repository = f"{owner}/{name}"
    repository_url = f"https://github.com/{expected_repository}"
    request_count = 0

    timeout = min(float(settings.GITHUB_SYNC_TIMEOUT_SECONDS), _SCAN_HTTP_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(timeout=timeout) as client:
        metadata = await _github_get_async(
            client,
            f"{api_base}/repos/{repo_path}",
            token,
            deadline=deadline,
            max_response_bytes=1024 * 1024,
        )
        request_count += 1
        if (
            not isinstance(metadata, dict)
            or not isinstance(metadata.get("default_branch"), str)
        ):
            raise GitHubSyncError("GitHub repository metadata is incomplete.", status_code=502)
        if (
            isinstance(metadata.get("id"), bool)
            or metadata.get("id") != github_repository_id
            or str(metadata.get("full_name") or "").casefold()
            != expected_repository.casefold()
        ):
            raise GitHubSyncError(
                "GitHub repository identity did not match the project association.",
                status_code=404,
            )
        canonical_url = metadata.get("html_url")
        if isinstance(canonical_url, str) and canonical_url.startswith("https://"):
            repository_url = canonical_url.rstrip("/")

        default_branch = metadata["default_branch"]
        commit = await _github_get_async(
            client,
            f"{api_base}/repos/{repo_path}/commits/{quote(default_branch, safe='')}",
            token,
            deadline=deadline,
            max_response_bytes=1024 * 1024,
        )
        request_count += 1
        commit_sha = commit.get("sha") if isinstance(commit, dict) else None
        if not isinstance(commit_sha, str) or not commit_sha:
            raise GitHubSyncError("GitHub did not return the default branch commit.", status_code=502)

        tree = await _github_get_async(
            client,
            f"{api_base}/repos/{repo_path}/git/trees/{quote(commit_sha, safe='')}",
            token,
            deadline=deadline,
            params={"recursive": "1"},
            max_response_bytes=8 * 1024 * 1024,
        )
        request_count += 1
        entries = _tree_entries(tree)
        directory_structure: set[str] = set()
        for entry in entries:
            parts = entry["path"].split("/")
            for index in range(1, min(len(parts), 3)):
                directory_structure.add("/".join(parts[:index]))

        skipped: list[dict[str, str]] = []
        skipped_count = 0

        def skip(path: str, reason: str) -> None:
            nonlocal skipped_count
            skipped_count += 1
            if len(skipped) < MAX_SKIPPED_PATHS:
                skipped.append({"path": path, "reason": reason})

        candidates: list[dict[str, Any]] = []
        for entry in entries:
            path = entry["path"]
            reason = _skip_reason(path)
            if reason:
                skip(path, reason)
                continue
            size = entry.get("size")
            if not isinstance(size, int) or size < 0:
                skip(path, "invalid_file_size")
                continue
            if size > MAX_FILE_BYTES:
                skip(path, "file_size_limit")
                continue
            if not isinstance(entry.get("sha"), str):
                skip(path, "invalid_blob_reference")
                continue
            candidates.append(entry)

        candidates.sort(key=lambda entry: _priority(entry["path"]))
        selected: list[dict[str, Any]] = []
        expected_total_bytes = 0
        for entry in candidates:
            path = entry["path"]
            expected_size = entry["size"]
            if len(selected) >= MAX_FILES:
                skip(path, "file_count_limit")
                continue
            if expected_total_bytes + expected_size > MAX_TOTAL_BYTES:
                skip(path, "total_content_limit")
                continue
            if request_count + len(selected) >= _MAX_HTTP_REQUESTS:
                skip(path, "request_count_limit")
                continue
            selected.append(entry)
            expected_total_bytes += expected_size

        semaphore = asyncio.Semaphore(_MAX_PARALLEL_FILE_REQUESTS)

        async def fetch_entry(entry: dict[str, Any]) -> Any:
            async with semaphore:
                return await _github_get_async(
                    client,
                    f"{api_base}/repos/{repo_path}/git/blobs/{quote(entry['sha'], safe='')}",
                    token,
                    deadline=deadline,
                    max_response_bytes=(MAX_FILE_BYTES * 2) + 8192,
                )

        tasks = [asyncio.create_task(fetch_entry(entry)) for entry in selected]
        try:
            blobs = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        files: list[RepositoryFile] = []
        retrieved_bytes = 0
        for entry, blob in zip(selected, blobs):
            request_count += 1
            path = entry["path"]
            if not isinstance(blob, dict) or blob.get("encoding") != "base64":
                skip(path, "unsupported_blob_encoding")
                continue
            encoded = blob.get("content")
            if not isinstance(encoded, str):
                skip(path, "invalid_blob_content")
                continue
            try:
                content_bytes = base64.b64decode(encoded, validate=False)
            except (ValueError, binascii.Error):
                skip(path, "invalid_blob_content")
                continue
            if len(content_bytes) > MAX_FILE_BYTES:
                skip(path, "file_size_limit")
                continue
            if b"\x00" in content_bytes:
                skip(path, "binary_file")
                continue
            if retrieved_bytes + len(content_bytes) > MAX_TOTAL_BYTES:
                skip(path, "total_content_limit")
                continue
            try:
                content = content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                skip(path, "non_utf8_file")
                continue
            files.append(
                RepositoryFile(
                    path=path,
                    content=redact_secrets(content),
                    size_bytes=len(content_bytes),
                )
            )
            retrieved_bytes += len(content_bytes)

    return RepositorySnapshot(
        repository_id=repository_id,
        repository=f"{owner}/{name}",
        repository_url=repository_url,
        default_branch=default_branch,
        commit_sha=commit_sha,
        primary_language=metadata.get("language"),
        files=tuple(files),
        skipped=tuple(skipped),
        skipped_count=skipped_count,
        retrieved_bytes=retrieved_bytes,
        tree_truncated=bool(tree.get("truncated", False)) if isinstance(tree, dict) else False,
        directory_structure=tuple(sorted(directory_structure)[:80]),
    )
