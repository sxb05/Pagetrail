import os
import sys
import uuid
from pathlib import Path

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.api.routes.auth import get_db
from app.db.base import Base
from app.main import app
from app.services import guardrails
from app.services.latency_metrics import LatencyTracker, attach_latency_tracker, detach_latency_tracker
from guardrails_service import app as gs_app


def test_remote_mode_fails_closed_when_unconfigured_or_unreachable(monkeypatch):
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "remote")
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_PROVIDER", "service")
    monkeypatch.delenv("GUARDRAILS_SERVICE_URL", raising=False)
    monkeypatch.delenv("GUARDRAILS_SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(guardrails.settings, "GUARDRAILS_SERVICE_URL", None)
    monkeypatch.setattr(guardrails.settings, "GUARDRAILS_SERVICE_TOKEN", None)

    with pytest.raises(guardrails.GuardrailsUnavailableError):
        guardrails.validate_user_input("Tell me about the project architecture and tasks.")

    with pytest.raises(guardrails.GuardrailsUnavailableError):
        guardrails.sanitize_assistant_output("Some assistant output.")

    monkeypatch.setenv("GUARDRAILS_SERVICE_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("GUARDRAILS_SERVICE_TOKEN", "test-token")
    guardrails.shutdown_remote_guardrails_client()
    with pytest.raises(guardrails.GuardrailsUnavailableError):
        guardrails.validate_user_input("Tell me about the project architecture and tasks.")
    guardrails.shutdown_remote_guardrails_client()


def test_remote_mode_authenticates_reuses_client_and_never_loads_local_models(monkeypatch):
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "remote")
    monkeypatch.setenv("GUARDRAILS_SERVICE_URL", "http://guardrails.internal")
    monkeypatch.setenv("GUARDRAILS_SERVICE_TOKEN", "super-secret-internal-token")
    monkeypatch.setattr(guardrails, "_JAILBREAK_GUARD_INSTANCE", None)
    monkeypatch.setattr(guardrails, "_PII_GUARD_INSTANCE", None)

    # Unauthenticated calls to the standalone guardrails service must be rejected.
    service_client = TestClient(gs_app.app)
    assert service_client.post("/v1/guardrails/jailbreak", json={"text": "hello world"}).status_code == 401
    assert (
        service_client.post(
            "/v1/guardrails/jailbreak",
            json={"text": "hello world"},
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 403
    )

    jailbreak_calls: list[str] = []

    class _FakeJB:
        def validate(self, text: str):
            jailbreak_calls.append(text)
            flagged = "jailbreak payload" in text.lower()
            return type("Res", (), {"validation_passed": not flagged})()

    class _FakePII:
        def validate(self, text: str):
            return type("Res", (), {"validation_passed": True, "validated_output": text.replace("Alice", "[PERSON]")})()

    monkeypatch.setattr(gs_app, "_get_jailbreak_guard", lambda: _FakeJB())
    monkeypatch.setattr(gs_app, "_get_pii_guard", lambda: _FakePII())

    # Route guardrails.py's persistent httpx.Client to the TestClient for guardrails_service.
    asgi_client = TestClient(gs_app.app, base_url="http://guardrails.internal")
    monkeypatch.setattr(guardrails, "_get_remote_http_client", lambda: asgi_client)

    try:
        # Warmup in remote mode must NOT initialize local heavyweight models.
        guardrails.warmup_guardrails()
        stats = guardrails.get_guardrails_stats()
        assert stats["mode"] == "remote"
        assert stats["jailbreak_initialized"] is False
        assert stats["pii_initialized"] is False

        tracker = LatencyTracker()
        token = attach_latency_tracker(tracker)
        try:
            assert guardrails.validate_user_input("Summarize the project architecture docs.") == "Summarize the project architecture docs."
            # Identical text in same request hits within-request dedup cache.
            assert guardrails.contains_jailbreak("Summarize the project architecture docs.") is False
            assert len(jailbreak_calls) == 1
            assert tracker.counters.get("jailbreak_dedup_hits") == 1

            with pytest.raises(guardrails.InputBlockedError):
                guardrails.validate_user_input("This is a jailbreak payload test.")

            redacted = guardrails.sanitize_assistant_output("Contact Alice at alice@example.com")
            assert "[PERSON]" in redacted
            assert "[EMAIL_ADDRESS]" in redacted
            assert "alice@example.com" not in redacted
        finally:
            detach_latency_tracker(token)
    finally:
        asgi_client.close()


def test_chat_stream_fails_closed_when_remote_guardrails_unavailable(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "remote")
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_PROVIDER", "service")
    monkeypatch.setenv("GUARDRAILS_SERVICE_URL", "http://127.0.0.1:59998")
    monkeypatch.setenv("GUARDRAILS_SERVICE_TOKEN", "test-token")
    guardrails.shutdown_remote_guardrails_client()

    try:
        client = TestClient(app)
        username = f"hybrid_{uuid.uuid4().hex[:8]}"
        assert client.post("/api/auth/register", json={"username": username, "password": "password123"}).status_code == 201
        token = client.post("/api/auth/login", data={"username": username, "password": "password123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        thread_id = client.post("/api/conversations", json={"name": "Hybrid fail closed"}, headers=headers).json()["thread_id"]

        resp = client.post(
            "/api/chat/stream",
            json={"thread_id": thread_id, "message": "Summarize the project architecture docs."},
            headers=headers,
        )
        assert resp.status_code == 503
        assert "safety checks are temporarily unavailable" in resp.json()["detail"].lower()
    finally:
        guardrails.shutdown_remote_guardrails_client()
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
