import asyncio
import base64
import json
import os
import time
from datetime import datetime, timedelta, timezone

os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-key-at-least-32-characters"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.core.config import settings
from app.db.base import Base
from app.db.models import (
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    IntegrationRepository,
    IntegrationConnection,
    IntegrationProvider,
    Organization,
    Project,
    User,
)
from app.main import app
from app.api.routes import agent_ops
from app.services import repository_analysis, repository_tools
from app.services.github_sync import GitHubSyncError
from app.services.repository_tools import RepositoryFile, RepositorySnapshot
from app.services.scan_deadline import ScanDeadline


class _FakeAsyncClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


@pytest.fixture()
def client_and_repository(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(settings, "GITHUB_API_BASE_URL", "https://api.github.com")
    monkeypatch.setattr(settings, "GITHUB_SYNC_TIMEOUT_SECONDS", 2.0)
    monkeypatch.setattr(settings, "GITHUB_SYNC_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    client = TestClient(app)
    registered = client.post(
        "/api/auth/register",
        json={"username": "scan-owner", "password": "password123"},
    )
    assert registered.status_code == 201
    login = client.post(
        "/api/auth/login",
        data={"username": "scan-owner", "password": "password123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    organization = client.get("/api/organizations", headers=headers).json()[0]
    project = client.post(
        "/api/projects",
        headers=headers,
        json={"organization_id": organization["id"], "name": "Scan project"},
    ).json()

    with session_factory() as db:
        connection = IntegrationConnection(
            organization_id=organization["id"],
            connected_by=registered.json()["id"],
            provider=IntegrationProvider.GITHUB.value,
            external_account_id="test-installation",
            granted_scopes={"contents": "read"},
            connection_status="active",
            credential_reference="github_app:installation:777",
        )
        db.add(connection)
        db.flush()
        repository = IntegrationRepository(
            integration_connection_id=connection.id,
            project_id=project["id"],
            github_repository_id=9001,
            repository_full_name="acme/service",
            owner="acme",
            name="service",
            default_branch="main",
            is_active=True,
        )
        db.add(repository)
        db.commit()
        repository_id = repository.id
        connection_id = connection.id

    yield client, session_factory, headers, project["id"], repository_id, connection_id
    app.dependency_overrides.clear()
    engine.dispose()


def _snapshot(repository_id=1, files=None):
    return RepositorySnapshot(
        repository_id=repository_id,
        repository="acme/service",
        repository_url="https://github.com/acme/service",
        default_branch="main",
        commit_sha="a" * 40,
        primary_language="Python",
        files=tuple(
            files
            if files is not None
            else [RepositoryFile("README.md", "# service\n", 10)]
        ),
        skipped=(),
        skipped_count=0,
        retrieved_bytes=sum(file.size_bytes for file in files or [RepositoryFile("README.md", "# service\n", 10)]),
        tree_truncated=False,
        directory_structure=("src",),
    )


def _scan_payload(repository_id, key="request-key-0001", consent=False):
    return {
        "repository_id": repository_id,
        "idempotency_key": key,
        "llm_consent": consent,
    }


def _mock_installation_token(monkeypatch):
    async def fake_token(_installation_id, *, timeout_seconds):
        return "ghs-mock-token"

    monkeypatch.setattr(
        repository_tools,
        "create_installation_access_token_async",
        fake_token,
    )


def test_authorized_scan_persists_report_and_idempotent_replay(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, headers, project_id, repository_id, _ = client_and_repository
    _mock_installation_token(monkeypatch)
    calls = []
    async def fake_fetch(**kwargs):
        calls.append(kwargs)
        return _snapshot(kwargs["repository_id"])

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", fake_fetch)

    response = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id),
    )
    assert response.status_code == 201
    run = response.json()
    assert run["status"] == "completed"
    assert run["result"]["analysis_method"] == "deterministic"
    assert run["result"]["commit_sha"] == "a" * 40
    assert run["result"]["files_inspected"] == ["README.md"]
    assert run["result"]["remediation_suggestions"] == []

    repeated = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id),
    )
    assert repeated.status_code == 201
    assert repeated.json()["id"] == run["id"]
    assert len(calls) == 1

    listed = client.get(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
    )
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [run["id"]]
    detail = client.get(
        f"/api/projects/{project_id}/agent-ops/scans/{run['id']}",
        headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["id"] == run["id"]
    with session_factory() as db:
        events = (
            db.query(AgentEvent)
            .filter_by(agent_run_id=run["id"])
            .order_by(AgentEvent.sequence_number)
            .all()
        )
        assert [event.event_type for event in events] == [
            "repository_scan_started",
            "repository_scan_completed",
        ]


def test_project_and_organization_authorization_and_inactive_connections(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, owner_headers, project_id, repository_id, connection_id = client_and_repository
    external_calls = []
    async def fake_fetch(**kwargs):
        external_calls.append(kwargs)

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", fake_fetch)

    outsider = client.post(
        "/api/auth/register",
        json={"username": "scan-outsider", "password": "password123"},
    )
    assert outsider.status_code == 201
    outsider_login = client.post(
        "/api/auth/login",
        data={"username": "scan-outsider", "password": "password123"},
    )
    outsider_headers = {
        "Authorization": f"Bearer {outsider_login.json()['access_token']}"
    }
    unauthorized = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=outsider_headers,
        json=_scan_payload(repository_id),
    )
    assert unauthorized.status_code == 404

    wrong_project = client.post(
        f"/api/projects/{project_id + 999}/agent-ops/scans",
        headers=owner_headers,
        json=_scan_payload(repository_id, key="request-key-0002"),
    )
    assert wrong_project.status_code == 404
    assert not external_calls

    with session_factory() as db:
        connection = db.get(IntegrationConnection, connection_id)
        connection.connection_status = "inactive"
        db.commit()
    inactive = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=owner_headers,
        json=_scan_payload(repository_id, key="request-key-0003"),
    )
    assert inactive.status_code == 409
    assert not external_calls

    organization_id = client.get(
        "/api/organizations",
        headers=owner_headers,
    ).json()[0]["id"]
    second_project = client.post(
        "/api/projects",
        headers=owner_headers,
        json={"organization_id": organization_id, "name": "Other project"},
    ).json()
    cross_project = client.post(
        f"/api/projects/{second_project['id']}/agent-ops/scans",
        headers=owner_headers,
        json=_scan_payload(repository_id, key="request-key-0005"),
    )
    assert cross_project.status_code == 404

    with session_factory() as db:
        connection = db.get(IntegrationConnection, connection_id)
        connection.connection_status = "active"
        repository = db.get(IntegrationRepository, repository_id)
        repository.is_active = False
        db.commit()
    inactive_repository = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=owner_headers,
        json=_scan_payload(repository_id, key="request-key-0006"),
    )
    assert inactive_repository.status_code == 404

    with session_factory() as db:
        other_user = db.query(User).filter_by(username="scan-outsider").one()
        other_org = (
            db.query(Organization)
            .filter(Organization.created_by == other_user.id)
            .first()
        )
        connection = db.get(IntegrationConnection, connection_id)
        connection.connection_status = "active"
        connection.organization_id = other_org.id
        db.get(IntegrationRepository, repository_id).is_active = True
        db.commit()
    cross_org = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=owner_headers,
        json=_scan_payload(repository_id, key="request-key-0004"),
    )
    assert cross_org.status_code == 404
    assert not external_calls


def test_idempotency_key_cannot_be_reused_for_different_scan(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, headers, project_id, repository_id, connection_id = client_and_repository

    async def fake_fetch(**kwargs):
        return _snapshot(kwargs["repository_id"])

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", fake_fetch)
    key = "scope-key-0001"
    original = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id, key=key),
    )
    assert original.status_code == 201
    conflict = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id, key=key, consent=True),
    )
    assert conflict.status_code == 409

    with session_factory() as db:
        second_repository = IntegrationRepository(
            integration_connection_id=connection_id,
            project_id=project_id,
            github_repository_id=9002,
            repository_full_name="acme/other",
            owner="acme",
            name="other",
            default_branch="main",
            is_active=True,
        )
        db.add(second_repository)
        db.commit()
        second_repository_id = second_repository.id
    repository_conflict = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(second_repository_id, key=key),
    )
    assert repository_conflict.status_code == 409

    organization_id = client.get("/api/organizations", headers=headers).json()[0]["id"]
    second_project = client.post(
        "/api/projects",
        headers=headers,
        json={"organization_id": organization_id, "name": "Second scan project"},
    ).json()
    with session_factory() as db:
        second_project_repository = IntegrationRepository(
            integration_connection_id=connection_id,
            project_id=second_project["id"],
            github_repository_id=9001,
            repository_full_name="acme/service",
            owner="acme",
            name="service",
            default_branch="main",
            is_active=True,
        )
        db.add(second_project_repository)
        db.commit()
        second_project_repository_id = second_project_repository.id
    project_conflict = client.post(
        f"/api/projects/{second_project['id']}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(second_project_repository_id, key=key),
    )
    assert project_conflict.status_code == 409


def test_github_rate_limit_is_recorded_as_failed_scan(client_and_repository, monkeypatch):
    client, _, headers, project_id, repository_id, _ = client_and_repository
    async def fail_fetch(**_kwargs):
        raise GitHubSyncError(
            "GitHub API rate limit exceeded. Please retry later.",
            status_code=429,
        )

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", fail_fetch)
    response = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id),
    )
    assert response.status_code == 429
    runs = client.get(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
    ).json()["items"]
    assert len(runs) == 1
    assert runs[0]["status"] == "failed"
    assert runs[0]["error_summary"] == "GitHub API rate limit exceeded. Please retry later."
    assert runs[0]["result"]["partial"] is True
    assert runs[0]["result"]["files_inspected"] == []


def test_repository_tools_apply_file_content_path_and_request_limits(monkeypatch):
    _mock_installation_token(monkeypatch)
    monkeypatch.setattr(settings, "GITHUB_API_BASE_URL", "https://api.github.test")
    blob_content = {}
    entries = []
    for index in range(10):
        path = f"src/module{index}.py"
        content = (f"# module {index}\n" + "x" * 61_000).encode()
        blob_sha = f"blob{index}"
        blob_content[blob_sha] = content
        entries.append(
            {"type": "blob", "path": path, "sha": blob_sha, "size": len(content)}
        )
    dockerfile = b"FROM python\n"
    blob_content["dockerfile"] = dockerfile
    entries.append(
        {
            "type": "blob",
            "path": "Dockerfile",
            "sha": "dockerfile",
            "size": len(dockerfile),
        }
    )
    entries.extend(
        [
            {"type": "blob", "path": ".env", "sha": "env", "size": 20},
            {"type": "blob", "path": "package-lock.json", "sha": "lock", "size": 20},
            {"type": "blob", "path": "src/too-large.py", "sha": "large", "size": 70_000},
            {"type": "blob", "path": "node_modules/pkg/index.js", "sha": "generated", "size": 10},
        ]
    )
    api_calls = []

    async def fake_get(_client, url, _token, **_kwargs):
        api_calls.append(url)
        if url.endswith("/repos/acme/service"):
            return {
                "id": 9001,
                "full_name": "acme/service",
                "html_url": "https://github.com/acme/service",
                "default_branch": "main",
                "language": "Python",
            }
        if "/commits/" in url:
            return {"sha": "b" * 40}
        if "/git/trees/" in url:
            return {"tree": entries, "truncated": False}
        blob_sha = url.rsplit("/", 1)[-1]
        content = blob_content[blob_sha]
        return {
            "encoding": "base64",
            "content": base64.b64encode(content).decode(),
        }

    monkeypatch.setattr(repository_tools, "_github_get_async", fake_get)
    monkeypatch.setattr(
        repository_tools.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(),
    )
    snapshot = asyncio.run(
        repository_tools.fetch_repository_snapshot(
            repository_id=9,
            github_repository_id=9001,
            owner="acme",
            name="service",
            installation_id=777,
            deadline=ScanDeadline.start(),
        )
    )
    assert len(snapshot.files) == 9
    assert snapshot.files[0].path == "Dockerfile"
    assert snapshot.retrieved_bytes <= repository_tools.MAX_TOTAL_BYTES
    assert all(len(file.content.encode()) <= repository_tools.MAX_FILE_BYTES for file in snapshot.files)
    assert len(api_calls) <= repository_tools.MAX_FILES + 3
    skipped = {item["path"]: item["reason"] for item in snapshot.skipped}
    assert skipped[".env"] == "sensitive_file"
    assert skipped["package-lock.json"] == "lockfile"
    assert skipped["src/too-large.py"] == "file_size_limit"
    assert skipped["node_modules/pkg/index.js"] == "generated_or_dependency_directory"
    assert skipped["src/module8.py"] == "total_content_limit"


def test_github_api_rate_limit_error_is_not_swallowed(monkeypatch):
    _mock_installation_token(monkeypatch)

    async def fake_get(*_args, **_kwargs):
        raise GitHubSyncError("GitHub API rate limit exceeded.", status_code=429)

    monkeypatch.setattr(repository_tools, "_github_get_async", fake_get)
    monkeypatch.setattr(
        repository_tools.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(),
    )
    with pytest.raises(GitHubSyncError) as error:
        asyncio.run(
            repository_tools.fetch_repository_snapshot(
                repository_id=1,
                github_repository_id=9001,
                owner="acme",
                name="service",
                installation_id=777,
                deadline=ScanDeadline.start(),
            )
        )
    assert error.value.status_code == 429


def test_repository_tool_rejects_mismatched_github_repository_identity(monkeypatch):
    _mock_installation_token(monkeypatch)
    calls = []

    async def fake_get(_client, url, _token, **_kwargs):
        calls.append(url)
        return {
            "id": 12345,
            "full_name": "acme/service",
            "default_branch": "main",
        }

    monkeypatch.setattr(repository_tools, "_github_get_async", fake_get)
    monkeypatch.setattr(
        repository_tools.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(),
    )
    with pytest.raises(GitHubSyncError) as error:
        asyncio.run(
            repository_tools.fetch_repository_snapshot(
                repository_id=1,
                github_repository_id=9001,
                owner="acme",
                name="service",
                installation_id=777,
                deadline=ScanDeadline.start(),
            )
        )
    assert error.value.status_code == 404
    assert len(calls) == 1


def test_repository_tools_cap_file_count(monkeypatch):
    _mock_installation_token(monkeypatch)
    entries = [
        {
            "type": "blob",
            "path": f"src/file{index:02}.py",
            "sha": f"blob{index}",
            "size": 20,
        }
        for index in range(45)
    ]
    blob_requests = []

    async def fake_get(_client, url, _token, **_kwargs):
        if url.endswith("/repos/acme/service"):
            return {
                "id": 9001,
                "full_name": "acme/service",
                "default_branch": "main",
            }
        if "/commits/" in url:
            return {"sha": "c" * 40}
        if "/git/trees/" in url:
            return {"tree": entries}
        blob_requests.append(url)
        return {
            "encoding": "base64",
            "content": base64.b64encode(b"print('ok')\n").decode(),
        }

    monkeypatch.setattr(repository_tools, "_github_get_async", fake_get)
    monkeypatch.setattr(
        repository_tools.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(),
    )
    snapshot = asyncio.run(
        repository_tools.fetch_repository_snapshot(
            repository_id=1,
            github_repository_id=9001,
            owner="acme",
            name="service",
            installation_id=777,
            deadline=ScanDeadline.start(),
        )
    )
    assert len(snapshot.files) == repository_tools.MAX_FILES
    assert len(blob_requests) == repository_tools.MAX_FILES
    assert snapshot.skipped_count == 5


def test_github_response_stream_is_cancelled_at_deadline():
    deadline = ScanDeadline(started_at=time.monotonic() - 51.95)

    class SlowResponse:
        status_code = 200
        headers = {}

        def __init__(self):
            self.closed = False
            self.cancelled = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            self.closed = True

        async def aiter_bytes(self):
            try:
                await asyncio.sleep(10)
            finally:
                self.cancelled = True
            yield b"{}"

    response = SlowResponse()

    class SlowClient:
        def stream(self, *_args, **_kwargs):
            return response

    with pytest.raises(TimeoutError):
        asyncio.run(
            repository_tools._github_get_async(
                SlowClient(),
                "https://api.github.test/repos/acme/service",
                "not-a-real-token",
                deadline=deadline,
                max_response_bytes=1024,
            )
        )
    assert response.cancelled is True
    assert response.closed is True


def test_secret_redaction_precedes_deterministic_and_llm_analysis(monkeypatch):
    redacted = repository_tools.redact_secrets(
        'API_KEY = "ghp_abcdefghijklmnopqrstuvwxyz123456"\n'
        'AWS_SECRET_ACCESS_KEY = "password with spaces"\n'
        "GITHUB_TOKEN = ghp_abcdefghijklmnopqrstuvwxyz123456\n"
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz.123456\n"
    )
    assert "ghp_" not in redacted
    assert "password with spaces" not in redacted
    assert "abcdefghijklmnopqrstuvwxyz.123456" not in redacted
    assert "[REDACTED]" in redacted

    source = "def handler():\n    return 'safe'\n"
    snapshot = _snapshot(
        files=[RepositoryFile("app.py", source, len(source.encode()))]
    )
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")

    async def forbidden_model(_messages, **_kwargs):
        raise AssertionError("Gemini must not be constructed without consent.")

    monkeypatch.setattr(repository_analysis, "_invoke_gemini", forbidden_model)
    report = repository_analysis.analyze_repository(snapshot, llm_consent=False)
    assert report.analysis_method == "deterministic"
    assert report.model is None

    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    unavailable = repository_analysis.analyze_repository(snapshot, llm_consent=True)
    assert unavailable.analysis_method == "deterministic"
    assert any("Gemini is not configured" in item for item in unavailable.limitations)


def test_secret_redaction_covers_common_credentials_and_database_urls():
    secrets = [
        "ghp_abcdefghijklmnopqrstuvwxyz123456",
        "AIza0123456789abcdefghijklmnopqrstuvwxyzABC",
        "eyJabcdefghijk.eyJabcdefghijk.eyJabcdefghijk",
        "private-key-material",
        "db-password",
        "super-secret-value",
    ]
    source = (
        f"GITHUB_TOKEN={secrets[0]}\n"
        f"GOOGLE_API_KEY={secrets[1]}\n"
        f"JWT={secrets[2]}\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        f"{secrets[3]}\n"
        "-----END RSA PRIVATE KEY-----\n"
        f"DATABASE_URL=postgresql://dbuser:{secrets[4]}@db.example.test/app\n"
        f"APP_SECRET={secrets[5]}\n"
    )
    redacted = repository_tools.redact_secrets(source)
    assert all(secret not in redacted for secret in secrets)
    assert redacted.count("[REDACTED]") >= len(secrets)


def test_scan_deadline_cancels_github_work_and_persists_failed_status(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, headers, project_id, repository_id, _ = client_and_repository
    deadline = ScanDeadline(started_at=time.monotonic() - 50.0)
    monkeypatch.setattr(agent_ops.ScanDeadline, "start", lambda: deadline)
    was_cancelled = []

    async def slow_fetch(**_kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            was_cancelled.append(True)

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", slow_fetch)
    response = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id, key="deadline-key-01"),
    )
    assert response.status_code == 504
    assert was_cancelled == [True]
    with session_factory() as db:
        run = db.query(agent_ops.AgentRun).one()
        events = (
            db.query(AgentEvent)
            .filter_by(agent_run_id=run.id)
            .order_by(AgentEvent.sequence_number)
            .all()
        )
        assert run.status == agent_ops.AgentRunStatus.FAILED
        assert run.error_summary == "Repository scan exceeded its end-to-end deadline."
        assert [event.event_type for event in events] == [
            "repository_scan_started",
            "repository_scan_failed",
        ]


def test_scan_deadline_cancels_gemini_and_persists_failed_status(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, headers, project_id, repository_id, _ = client_and_repository
    deadline = ScanDeadline(started_at=time.monotonic() - 50.0)
    monkeypatch.setattr(agent_ops.ScanDeadline, "start", lambda: deadline)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    cancelled = []

    async def immediate_fetch(**kwargs):
        return _snapshot(kwargs["repository_id"])

    async def slow_model(_messages, **_kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.append(True)

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", immediate_fetch)
    monkeypatch.setattr(repository_analysis, "_invoke_gemini", slow_model)
    response = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id, key="gemini-deadline-01", consent=True),
    )
    assert response.status_code == 504
    assert cancelled == [True]
    with session_factory() as db:
        run = db.query(AgentRun).one()
        assert run.status == AgentRunStatus.FAILED
        assert run.error_summary == "Repository scan exceeded its end-to-end deadline."


def test_stale_running_scan_is_finalized_on_idempotent_replay(
    client_and_repository,
    monkeypatch,
):
    client, session_factory, headers, project_id, repository_id, _ = client_and_repository
    key = "interrupted-key-01"
    with session_factory() as db:
        project = db.get(Project, project_id)
        user = db.query(User).filter_by(username="scan-owner").one()
        run = AgentRun(
            organization_id=project.organization_id,
            project_id=project_id,
            requested_by=user.id,
            goal="Repository intelligence scan for acme/service",
            status=AgentRunStatus.RUNNING,
            execution_plan={
                "type": "repository_intelligence",
                "repository_id": repository_id,
                "repository": "acme/service",
                "request_fingerprint": agent_ops._request_fingerprint(
                    project_id,
                    repository_id,
                    False,
                ),
            },
            idempotency_key=agent_ops._idempotency_key(key),
            started_at=datetime.now(timezone.utc)
            - timedelta(seconds=agent_ops.MAX_SCAN_DURATION_SECONDS + 1),
        )
        db.add(run)
        db.flush()
        db.add(
            AgentEvent(
                agent_run_id=run.id,
                event_type="repository_scan_started",
                event_payload={"repository_id": repository_id},
                sequence_number=1,
            )
        )
        db.commit()
        run_id = run.id

    async def forbidden_fetch(**_kwargs):
        raise AssertionError("A stale idempotent replay must not start another scan.")

    monkeypatch.setattr(agent_ops, "fetch_repository_snapshot", forbidden_fetch)
    response = client.post(
        f"/api/projects/{project_id}/agent-ops/scans",
        headers=headers,
        json=_scan_payload(repository_id, key=key),
    )
    assert response.status_code == 201
    assert response.json()["id"] == run_id
    assert response.json()["status"] == "failed"
    assert response.json()["error_summary"] == "Repository scan was interrupted before completion."

    detail_key = "interrupted-key-02"
    with session_factory() as db:
        project = db.get(Project, project_id)
        user = db.query(User).filter_by(username="scan-owner").one()
        stale_run = AgentRun(
            organization_id=project.organization_id,
            project_id=project_id,
            requested_by=user.id,
            goal="Repository intelligence scan for acme/service",
            status=AgentRunStatus.RUNNING,
            execution_plan={
                "type": "repository_intelligence",
                "repository_id": repository_id,
                "repository": "acme/service",
                "request_fingerprint": agent_ops._request_fingerprint(
                    project_id,
                    repository_id,
                    False,
                ),
            },
            idempotency_key=agent_ops._idempotency_key(detail_key),
            started_at=datetime.now(timezone.utc)
            - timedelta(seconds=agent_ops.MAX_SCAN_DURATION_SECONDS + 1),
        )
        db.add(stale_run)
        db.flush()
        db.add(
            AgentEvent(
                agent_run_id=stale_run.id,
                event_type="repository_scan_started",
                event_payload={"repository_id": repository_id},
                sequence_number=1,
            )
        )
        db.commit()
        stale_run_id = stale_run.id

    detail = client.get(
        f"/api/projects/{project_id}/agent-ops/scans/{stale_run_id}",
        headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["status"] == "failed"
    assert detail.json()["error_summary"] == "Repository scan was interrupted before completion."


def test_consent_uses_bounded_redacted_context_and_validates_evidence(monkeypatch):
    secret_source = (
        "def handler():\n"
        '    api_key = "ghp_abcdefghijklmnopqrstuvwxyz123456"\n'
        "    return api_key\n"
    )
    redacted_source = repository_tools.redact_secrets(secret_source)
    snapshot = _snapshot(
        files=[RepositoryFile("app.py", redacted_source, len(secret_source.encode()))]
    )
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    observed = {}

    async def fake_invoke(messages, **_kwargs):
        observed["prompt"] = "\n".join(str(message.content) for message in messages)
        return type(
            "Response",
            (),
            {
                "content": json.dumps(
                    {
                        "findings": [
                            {
                                "title": "Potentially unsafe key handling",
                                "category": "security",
                                "severity": "medium",
                                "explanation": (
                                    "The source includes "
                                    "ghp_abcdefghijklmnopqrstuvwxyz123456."
                                ),
                                "affected_file": "app.py",
                                "start_line": 2,
                                "end_line": 2,
                                "evidence_excerpt": "api_key = \"[REDACTED]\"",
                                "confidence": 0.6,
                                "recommendation": "Load the key from a secret manager.",
                                "suggested_regression_test": "Verify credentials are not embedded in source.",
                                "potential_risks": ["Configuration migration is required."],
                            }
                        ]
                    }
                )
            },
        )()

    monkeypatch.setattr(repository_analysis, "_invoke_gemini", fake_invoke)
    report = repository_analysis.analyze_repository(snapshot, llm_consent=True)
    assert "ghp_" not in observed["prompt"]
    assert len(observed["prompt"].encode()) < 28 * 1024
    assert report.analysis_method == "deterministic+llm"
    assert report.findings[0].analysis_method == "llm_hypothesis"
    assert report.findings[0].source_url.endswith("#L2-L2")
    assert report.remediation_suggestions[0].requires_human_approval is True
    assert report.evidence[0].file_path == "app.py"
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in report.model_dump_json()

    large_snapshot = _snapshot(
        files=[
            RepositoryFile(f"module{index}.py", "x" * 4096, 4096)
            for index in range(10)
        ]
    )

    async def empty_findings(messages, **_kwargs):
        observed["large_prompt"] = "\n".join(
            str(message.content) for message in messages
        )
        return type(
            "Response",
            (),
            {"content": json.dumps({"findings": []})},
        )()

    monkeypatch.setattr(repository_analysis, "_invoke_gemini", empty_findings)
    repository_analysis.analyze_repository(large_snapshot, llm_consent=True)
    assert len(repository_analysis._llm_context(large_snapshot).encode()) <= (
        repository_analysis.MAX_LLM_CONTEXT_BYTES
    )
    assert len(observed["large_prompt"].encode()) < 26 * 1024

    async def unsupported_invoke(_messages, **_kwargs):
        return type(
            "Response",
            (),
            {
                "content": json.dumps(
                    {
                        "findings": [
                            {
                                "title": "Unsupported",
                                "category": "security",
                                "severity": "high",
                                "explanation": "This excerpt is invented.",
                                "affected_file": "missing.py",
                                "start_line": 1,
                                "end_line": 1,
                                "evidence_excerpt": "not in repository",
                                "confidence": 0.9,
                                "recommendation": "Fix it.",
                                "suggested_regression_test": "Add a test.",
                                "potential_risks": [],
                            },
                            {
                                "title": "Invalid category",
                                "category": "unverified",
                                "severity": "high",
                                "explanation": "The excerpt exists but its category is invalid.",
                                "affected_file": "app.py",
                                "start_line": 2,
                                "end_line": 2,
                                "evidence_excerpt": "api_key = \"[REDACTED]\"",
                                "confidence": 0.9,
                                "recommendation": "Fix it.",
                                "suggested_regression_test": "Add a test.",
                                "potential_risks": [],
                            }
                        ]
                    }
                )
            },
        )()

    monkeypatch.setattr(repository_analysis, "_invoke_gemini", unsupported_invoke)
    rejected = repository_analysis.analyze_repository(snapshot, llm_consent=True)
    assert rejected.findings == []
    assert rejected.evidence == []
    assert any("rejected" in item for item in rejected.limitations)
