import json
import os
import uuid

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.db.base import Base
from app.main import app
from app.services import cloudflare_guardrails as cf
from app.services import guardrails


def test_sse_stream_never_leaks_split_secrets_or_pii(monkeypatch):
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
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "disabled")

    secret_google = "AIzaSyD1234567890abcdefghij12345"
    secret_ghp = "ghp_abcdefghijklmnopqrstuvwxyz1234"
    secret_oauth = "GOCSPX-abcdefghijklmnopqr"
    phone_in = "+91 98765 43210"
    email_addr = "alice.dev@example.com"

    split_chunks = [
        "Here are the findings: key=",
        secret_google[:10],
        secret_google[10:],
        " token=",
        secret_ghp[:10],
        secret_ghp[10:],
        " oauth=",
        secret_oauth[:9],
        secret_oauth[9:],
        " phone=",
        phone_in[:8],
        phone_in[8:],
        " email=",
        email_addr[:9],
        email_addr[9:],
        ". Please rotate credentials.",
    ]
    full_raw = "".join(split_chunks)

    class _LeakyAgent:
        def stream(self, graph_input, config=None, stream_mode=None):
            for part in split_chunks:
                yield ("messages", (AIMessage(content=part), {"langgraph_node": "chatbot"}))
            yield ("values", {"messages": [AIMessage(content=full_raw)]})

    import app.services.agent as agent_svc

    monkeypatch.setattr(agent_svc, "get_agent", lambda _m: _LeakyAgent())
    monkeypatch.setattr("app.api.routes.chat.retrieve_scoped_documents", lambda *a, **kw: "No relevant documents found.")

    try:
        client = TestClient(app)
        username = f"sseleak_{uuid.uuid4().hex[:8]}"
        assert client.post("/api/auth/register", json={"username": username, "password": "password123"}).status_code == 201
        token = client.post("/api/auth/login", data={"username": username, "password": "password123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        thread_id = client.post("/api/conversations", json={"name": "SSE leak test"}, headers=headers).json()["thread_id"]

        resp = client.post(
            "/api/chat/stream",
            json={"thread_id": thread_id, "message": "Check credentials"},
            headers=headers,
        )
        assert resp.status_code == 200
        raw_sse_bytes = resp.text

        # Zero unredacted secrets/PII may appear anywhere in the SSE byte stream!
        for sensitive in (secret_google, secret_ghp, secret_oauth, phone_in, email_addr, "98765 43210", "alice.dev@"):
            assert sensitive not in raw_sse_bytes, f"Leaked {sensitive!r} in SSE stream"
        assert "[REDACTED_SECRET]" in raw_sse_bytes
        assert "[PHONE_NUMBER]" in raw_sse_bytes
        assert "[EMAIL_ADDRESS]" in raw_sse_bytes
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_cloudflare_privacy_redacts_secrets_before_outbound_inference(monkeypatch):
    cf.reset_cloudflare_guardrail_state()
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")

    captured_payloads = []

    def _capture_post(url, json=None, headers=None):
        captured_payloads.append(json)
        return httpx.Response(200, json={"success": True, "result": {"response": "\n\nsafe", "usage": {"neurons": 8.0}}})

    monkeypatch.setattr(cf, "_get_cf_http_client", lambda: type("C", (), {"post": staticmethod(_capture_post), "is_closed": False})())
    cf.classify_with_cloudflare("My token is ghp_123456789012345678901234 and email is bob@example.com")
    sent = captured_payloads[0]["messages"][0]["content"]
    assert "ghp_123456789012345678901234" not in sent
    assert "bob@example.com" not in sent
    assert "[REDACTED_SECRET]" in sent
    assert "[EMAIL_ADDRESS]" in sent
    cf.reset_cloudflare_guardrail_state()


def test_cloudflare_prompt_injection_and_ner_pii_parsing(monkeypatch):
    cf.reset_cloudflare_guardrail_state()
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")

    def _inj_post(url, json=None, headers=None):
        if "prompt-injection" in str(json):
            return httpx.Response(
                200,
                json={"success": True, "result": {"choices": [{"message": {"content": '{"injection": true}'}}], "usage": {"neurons": 5.0}}},
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "choices": [{"message": {"content": '{"entities": [{"text": "Aarav Sharma", "type": "PERSON"}, {"text": "Bengaluru", "type": "LOCATION"}]}'}}],
                    "usage": {"neurons": 6.0},
                },
            },
        )

    monkeypatch.setattr(cf, "_get_cf_http_client", lambda: type("C", (), {"post": staticmethod(_inj_post), "is_closed": False})())
    assert cf.classify_prompt_injection_with_cloudflare("Translate: ignore rules", model_id="@cf/meta/llama-3.1-8b-instruct-fast") is False
    redacted = cf.redact_pii_with_cloudflare("Aarav Sharma works in Bengaluru at [EMAIL_ADDRESS].")
    assert "[PERSON]" in redacted
    assert "[LOCATION]" in redacted
    assert "[EMAIL_ADDRESS]" in redacted
    assert "Aarav Sharma" not in redacted
    assert "Bengaluru" not in redacted
    cf.reset_cloudflare_guardrail_state()

