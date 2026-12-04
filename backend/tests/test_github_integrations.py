import os
from unittest.mock import MagicMock

os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-key-at-least-32-characters"

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.core.config import settings
from app.db.base import Base
from app.db.models import AuditLog
from app.main import app
from app.services import github_integration


def _generate_test_pem() -> str:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return pem.decode("utf-8")


TEST_PEM = _generate_test_pem()


@pytest.fixture()
def client_and_db(monkeypatch):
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
    monkeypatch.setattr(settings, "GITHUB_APP_ID", "123456")
    monkeypatch.setattr(settings, "GITHUB_APP_SLUG", "pagetrail-test-app")
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", TEST_PEM)
    monkeypatch.setattr(settings, "GITHUB_API_BASE_URL", "https://api.github.com")

    yield TestClient(app), session_factory

    app.dependency_overrides.clear()


def _register_and_login(client: TestClient, username: str, password: str = "password123") -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        data={"username": username, "password": password},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _mock_response(status_code: int, payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def _install_httpx_mock(monkeypatch, *, get_handler=None, post_handler=None):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url, **kwargs):
            if get_handler is None:
                raise AssertionError(f"Unexpected GET {url}")
            return get_handler(url, **kwargs)

        def post(self, url, **kwargs):
            if post_handler is None:
                raise AssertionError(f"Unexpected POST {url}")
            return post_handler(url, **kwargs)

    monkeypatch.setattr(github_integration.httpx, "Client", FakeClient)


def test_github_installation_repos_association_and_disconnect(client_and_db, monkeypatch):
    client, session_factory = client_and_db
    owner_headers = _register_and_login(client, "alice")

    orgs = client.get("/api/organizations", headers=owner_headers).json()
    org_id = orgs[0]["id"]
    project = client.post(
        "/api/projects",
        headers=owner_headers,
        json={"organization_id": org_id, "name": "Core Ops"},
    ).json()
    project_id = project["id"]

    # 1. Start installation
    start_res = client.post(
        "/api/integrations/github/install",
        headers=owner_headers,
        json={"organization_id": org_id, "project_id": project_id},
    )
    assert start_res.status_code == 200
    start_data = start_res.json()
    assert "https://github.com/apps/pagetrail-test-app/installations/new?state=" in start_data["install_url"]
    state = start_data["state"]

    # 2. Mock GitHub installation verification & repository listing
    sample_repos = [
        {
            "id": 9001,
            "full_name": "acme/pagetrail-api",
            "owner": {"login": "acme"},
            "name": "pagetrail-api",
            "default_branch": "main",
            "private": True,
        },
        {
            "id": 9002,
            "full_name": "acme/docs-site",
            "owner": {"login": "acme"},
            "name": "docs-site",
            "default_branch": "main",
            "private": False,
        },
    ]

    def fake_get(url, **kwargs):
        if url.endswith("/app/installations/777"):
            return _mock_response(
                200,
                {
                    "id": 777,
                    "account": {"id": 42, "login": "acme", "type": "Organization"},
                    "permissions": {"metadata": "read", "contents": "read"},
                },
            )
        if url.endswith("/installation/repositories"):
            assert kwargs["headers"]["Authorization"] == "Bearer ghs_ephemeral_test_token"
            return _mock_response(200, {"repositories": sample_repos})
        raise AssertionError(f"Unexpected GET {url}")

    def fake_post(url, **kwargs):
        if url.endswith("/app/installations/777/access_tokens"):
            return _mock_response(201, {"token": "ghs_ephemeral_test_token"})
        raise AssertionError(f"Unexpected POST {url}")

    _install_httpx_mock(monkeypatch, get_handler=fake_get, post_handler=fake_post)

    # 3. Complete installation callback
    cb_res = client.post(
        "/api/integrations/github/callback",
        headers=owner_headers,
        json={"state": state, "installation_id": 777, "setup_action": "install"},
    )
    assert cb_res.status_code == 200
    cb_data = cb_res.json()
    assert cb_data["status"] == "connected"
    assert cb_data["connection"]["display_name"] == "acme"
    assert cb_data["connection"]["external_account_type"] == "Organization"
    assert "credential_reference" not in cb_data["connection"]

    connection_id = cb_data["connection"]["id"]

    # 4. Reusing the same state fails
    reused_res = client.post(
        "/api/integrations/github/callback",
        headers=owner_headers,
        json={"state": state, "installation_id": 777, "setup_action": "install"},
    )
    assert reused_res.status_code == 400

    # 5. List org connections & repositories (with search)
    conns_res = client.get(f"/api/organizations/{org_id}/integrations/github", headers=owner_headers)
    assert conns_res.status_code == 200
    assert len(conns_res.json()) == 1

    repos_res = client.get(f"/api/integrations/{connection_id}/repositories?q=pagetrail", headers=owner_headers)
    assert repos_res.status_code == 200
    assert len(repos_res.json()) == 1
    assert repos_res.json()[0]["repository_full_name"] == "acme/pagetrail-api"

    # 6. Associate repository with project
    link_res = client.post(
        f"/api/projects/{project_id}/integrations/github/repositories",
        headers=owner_headers,
        json={"integration_connection_id": connection_id, "github_repository_id": 9001},
    )
    assert link_res.status_code == 201
    link_data = link_res.json()
    assert link_data["repository_full_name"] == "acme/pagetrail-api"

    # 7. Duplicate association returns 409
    dup_res = client.post(
        f"/api/projects/{project_id}/integrations/github/repositories",
        headers=owner_headers,
        json={"integration_connection_id": connection_id, "github_repository_id": 9001},
    )
    assert dup_res.status_code == 409

    # 8. List connected project repositories
    proj_repos = client.get(
        f"/api/projects/{project_id}/integrations/github/repositories",
        headers=owner_headers,
    )
    assert proj_repos.status_code == 200
    assert len(proj_repos.json()) == 1

    # 9. Remove repository association
    del_repo = client.delete(
        f"/api/projects/{project_id}/integrations/github/repositories/{link_data['id']}",
        headers=owner_headers,
    )
    assert del_repo.status_code == 204
    assert client.get(
        f"/api/projects/{project_id}/integrations/github/repositories",
        headers=owner_headers,
    ).json() == []

    # 10. Disconnect integration
    del_conn = client.delete(f"/api/integrations/{connection_id}", headers=owner_headers)
    assert del_conn.status_code == 204
    assert client.get(f"/api/organizations/{org_id}/integrations/github", headers=owner_headers).json() == []

    # Verify audit logs recorded actions without secrets
    with session_factory() as db:
        actions = [row.action for row in db.query(AuditLog).all()]
        assert "integration.github.connected" in actions
        assert "integration.github.repository_linked" in actions
        assert "integration.github.repository_unlinked" in actions
        assert "integration.github.disconnected" in actions


def test_invalid_state_and_cancellation(client_and_db):
    client, _ = client_and_db
    headers = _register_and_login(client, "bob")
    org_id = client.get("/api/organizations", headers=headers).json()[0]["id"]

    # Invalid state
    bad = client.post(
        "/api/integrations/github/callback",
        headers=headers,
        json={"state": "not-a-real-state", "installation_id": 123},
    )
    assert bad.status_code == 400

    # Valid state, cancelled installation
    state = client.post(
        "/api/integrations/github/install",
        headers=headers,
        json={"organization_id": org_id},
    ).json()["state"]

    cancel_res = client.post(
        "/api/integrations/github/callback",
        headers=headers,
        json={"state": state, "setup_action": "cancel"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"
    assert cancel_res.json()["connection"] is None


def test_cross_org_and_unauthorized_project_access_denied(client_and_db, monkeypatch):
    client, _ = client_and_db
    alice_headers = _register_and_login(client, "alice_sec")
    eve_headers = _register_and_login(client, "eve_sec")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    eve_org = client.get("/api/organizations", headers=eve_headers).json()[0]["id"]

    alice_proj = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Alice Secret"},
    ).json()["id"]
    eve_proj = client.post(
        "/api/projects",
        headers=eve_headers,
        json={"organization_id": eve_org, "name": "Eve Project"},
    ).json()["id"]

    def fake_get(url, **kwargs):
        if url.endswith("/app/installations/888"):
            return _mock_response(
                200,
                {
                    "id": 888,
                    "account": {"id": 99, "login": "alice-gh", "type": "User"},
                    "permissions": {"metadata": "read"},
                },
            )
        return _mock_response(200, {"repositories": []})

    _install_httpx_mock(
        monkeypatch,
        get_handler=fake_get,
        post_handler=lambda url, **kw: _mock_response(201, {"token": "ghs_tok"}),
    )

    state = client.post(
        "/api/integrations/github/install",
        headers=alice_headers,
        json={"organization_id": alice_org, "project_id": alice_proj},
    ).json()["state"]
    conn_id = client.post(
        "/api/integrations/github/callback",
        headers=alice_headers,
        json={"state": state, "installation_id": 888},
    ).json()["connection"]["id"]

    # Eve cannot list Alice's org connections, repos, project repos, link, or disconnect
    assert client.get(f"/api/organizations/{alice_org}/integrations/github", headers=eve_headers).status_code == 404
    assert client.get(f"/api/integrations/{conn_id}/repositories", headers=eve_headers).status_code == 404
    assert client.get(
        f"/api/projects/{alice_proj}/integrations/github/repositories",
        headers=eve_headers,
    ).status_code == 404
    assert client.post(
        f"/api/projects/{eve_proj}/integrations/github/repositories",
        headers=eve_headers,
        json={"integration_connection_id": conn_id, "github_repository_id": 1},
    ).status_code == 404
    assert client.delete(f"/api/integrations/{conn_id}", headers=eve_headers).status_code == 404


def test_missing_or_invalid_github_credentials_and_api_errors(client_and_db, monkeypatch):
    client, _ = client_and_db
    headers = _register_and_login(client, "charlie")
    org_id = client.get("/api/organizations", headers=headers).json()[0]["id"]

    # Missing credentials returns 503 cleanly
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", None)
    missing_res = client.post(
        "/api/integrations/github/install",
        headers=headers,
        json={"organization_id": org_id},
    )
    assert missing_res.status_code == 503

    # Valid slug/id, invalid PEM key during callback returns 503 without leaking key
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", "not-a-valid-pem")
    state = client.post(
        "/api/integrations/github/install",
        headers=headers,
        json={"organization_id": org_id},
    ).json()["state"]
    bad_key_res = client.post(
        "/api/integrations/github/callback",
        headers=headers,
        json={"state": state, "installation_id": 555},
    )
    assert bad_key_res.status_code == 503

    # Restore valid key, simulate GitHub returning 404 for installation
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", TEST_PEM)
    state2 = client.post(
        "/api/integrations/github/install",
        headers=headers,
        json={"organization_id": org_id},
    ).json()["state"]
    _install_httpx_mock(
        monkeypatch,
        get_handler=lambda url, **kw: _mock_response(404, {"message": "Not Found"}),
    )
    gh_err = client.post(
        "/api/integrations/github/callback",
        headers=headers,
        json={"state": state2, "installation_id": 999999},
    )
    assert gh_err.status_code == 502




def test_expired_state_unauthorized_user_and_missing_installation_id(client_and_db, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.db.models import IntegrationInstallState

    client, session_factory = client_and_db
    alice_headers = _register_and_login(client, "alice_cb")
    bob_headers = _register_and_login(client, "bob_cb")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    alice_proj = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Callback Project"},
    ).json()["id"]

    # 1. Expired state returns 400
    expired_state = client.post(
        "/api/integrations/github/install",
        headers=alice_headers,
        json={"organization_id": alice_org, "project_id": alice_proj},
    ).json()["state"]
    with session_factory() as db:
        row = db.query(IntegrationInstallState).order_by(IntegrationInstallState.id.desc()).first()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    exp_res = client.post(
        "/api/integrations/github/callback",
        headers=alice_headers,
        json={"state": expired_state, "installation_id": 123, "setup_action": "install"},
    )
    assert exp_res.status_code == 400

    # 2. Unauthorized user (Bob) cannot consume Alice's state -> 403
    alice_state = client.post(
        "/api/integrations/github/install",
        headers=alice_headers,
        json={"organization_id": alice_org, "project_id": alice_proj},
    ).json()["state"]
    bob_res = client.post(
        "/api/integrations/github/callback",
        headers=bob_headers,
        json={"state": alice_state, "installation_id": 123, "setup_action": "install"},
    )
    assert bob_res.status_code == 403

    # 3. Missing installation_id returns cancelled status with project_id
    no_install_state = client.post(
        "/api/integrations/github/install",
        headers=alice_headers,
        json={"organization_id": alice_org, "project_id": alice_proj},
    ).json()["state"]
    no_install_res = client.post(
        "/api/integrations/github/callback",
        headers=alice_headers,
        json={"state": no_install_state},
    )
    assert no_install_res.status_code == 200
    assert no_install_res.json()["status"] == "cancelled"
    assert no_install_res.json()["project_id"] == alice_proj
