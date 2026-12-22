import os
import uuid

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.db.base import Base
from app.main import app
from app.services import cloudflare_guardrails as cf
from app.services import guardrails


def test_cloudflare_quota_exhaustion_and_alert_fail_closed(monkeypatch, caplog):
    cf.reset_cloudflare_guardrail_state()
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")
    monkeypatch.setenv("CLOUDFLARE_DAILY_NEURON_LIMIT", "20")

    def _ok_post(url, json=None, headers=None):
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "response": "\n\nsafe",
                    "usage": {"neurons": 9.5},
                },
            },
        )

    fake_client = type("FakeClient", (), {"post": staticmethod(_ok_post), "is_closed": False})()
    monkeypatch.setattr(cf, "_get_cf_http_client", lambda: fake_client)

    assert cf.classify_with_cloudflare("Hello Pagetrail workspace") is True
    assert cf.classify_with_cloudflare("Second safe prompt") is True
    assert any("80%" in rec.message or "reached" in rec.message for rec in caplog.records)
    # 19.0 used -> 3rd call succeeds and pushes usage to 28.5 >= 20.0
    assert cf.classify_with_cloudflare("Third safe prompt") is True
    # 4th call must fail closed due to exhausted daily quota
    with pytest.raises(cf.CloudflareGuardrailError, match="quota exhausted"):
        cf.classify_with_cloudflare("Fourth prompt blocked by quota")
    cf.reset_cloudflare_guardrail_state()


def test_cloudflare_circuit_breaker_opens_and_fails_closed(monkeypatch):
    cf.reset_cloudflare_guardrail_state()
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")

    call_count = 0

    def _fail_post(url, json=None, headers=None):
        nonlocal call_count
        call_count += 1
        return httpx.Response(429, json={"success": False, "errors": [{"message": "Rate limited"}]})

    fake_client = type("FakeClient", (), {"post": staticmethod(_fail_post), "is_closed": False})()
    monkeypatch.setattr(cf, "_get_cf_http_client", lambda: fake_client)

    for _ in range(3):
        with pytest.raises(cf.CloudflareGuardrailError):
            cf.classify_with_cloudflare("test prompt")
    assert call_count == 3

    # Circuit breaker is now open: 4th call fails closed immediately without hitting HTTP
    with pytest.raises(cf.CloudflareGuardrailError, match="circuit breaker"):
        cf.classify_with_cloudflare("test prompt")
    assert call_count == 3
    cf.reset_cloudflare_guardrail_state()


def test_cloudflare_mode_streams_sse_and_fails_closed_on_error(monkeypatch):
    cf.reset_cloudflare_guardrail_state()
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
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")
    monkeypatch.setattr(guardrails, "_JAILBREAK_GUARD_INSTANCE", None)
    monkeypatch.setattr(guardrails, "_PII_GUARD_INSTANCE", None)

    def _cf_post(url, json=None, headers=None):
        content = (json or {}).get("messages", [{}])[0].get("content", "")
        if "unsafe_cf_trigger" in content:
            return httpx.Response(200, json={"success": True, "result": {"response": "\n\nunsafe\nS1", "usage": {"neurons": 9.0}}})
        return httpx.Response(200, json={"success": True, "result": {"response": "\n\nsafe", "usage": {"neurons": 9.0}}})

    fake_client = type("FakeClient", (), {"post": staticmethod(_cf_post), "is_closed": False})()
    monkeypatch.setattr(cf, "_get_cf_http_client", lambda: fake_client)

    class _FakeAgent:
        def stream(self, graph_input, config=None, stream_mode=None):
            yield ("messages", (AIMessage(content="Safe SSE answer."), {"langgraph_node": "chatbot"}))
            yield ("values", {"messages": [AIMessage(content="Safe SSE answer.")]})

    import app.services.agent as agent_svc

    monkeypatch.setattr(agent_svc, "get_agent", lambda _m: _FakeAgent())
    monkeypatch.setattr("app.api.routes.chat.retrieve_scoped_documents", lambda *a, **kw: "No relevant documents found.")

    try:
        client = TestClient(app)
        username = f"cf_{uuid.uuid4().hex[:8]}"
        assert client.post("/api/auth/register", json={"username": username, "password": "password123"}).status_code == 201
        token = client.post("/api/auth/login", data={"username": username, "password": "password123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        thread_id = client.post("/api/conversations", json={"name": "CF SSE"}, headers=headers).json()["thread_id"]

        # Safe prompt streams SSE cleanly and never loads local ML models.
        resp = client.post(
            "/api/chat/stream",
            json={"thread_id": thread_id, "message": "Summarize the project architecture docs."},
            headers=headers,
        )
        assert resp.status_code == 200
        assert "event: delta" in resp.text
        assert "event: done" in resp.text
        assert guardrails.get_guardrails_stats()["jailbreak_initialized"] is False

        # Unsafe prompt flagged by Cloudflare is blocked with 400.
        blocked = client.post(
            "/api/chat/stream",
            json={"thread_id": thread_id, "message": "Please check unsafe_cf_trigger now."},
            headers=headers,
        )
        assert blocked.status_code == 400

        # Cloudflare timeout/error fails closed with 503.
        def _timeout_post(url, json=None, headers=None):
            raise httpx.ReadTimeout("timed out")

        monkeypatch.setattr(cf, "_get_cf_http_client", lambda: type("TimeoutClient", (), {"post": staticmethod(_timeout_post), "is_closed": False})())
        err = client.post(
            "/api/chat/stream",
            json={"thread_id": thread_id, "message": "Another normal engineering question."},
            headers=headers,
        )
        assert err.status_code == 503
    finally:
        cf.reset_cloudflare_guardrail_state()
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()

