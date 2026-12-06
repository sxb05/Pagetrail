import sys
from types import SimpleNamespace

from app.core.config import Settings, settings
from app.services import rag


def test_google_oauth_ids_are_settings_fields(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "backend-client")
    monkeypatch.setenv("VITE_GOOGLE_CLIENT_ID", "frontend-client")

    loaded = Settings(_env_file=None)

    assert loaded.GOOGLE_CLIENT_ID == "backend-client"
    assert loaded.VITE_GOOGLE_CLIENT_ID == "frontend-client"


def test_embeddings_use_settings_without_process_environment(monkeypatch):
    calls = []

    class FakeEmbeddings:
        def __init__(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setitem(
        sys.modules,
        "langchain_google_genai",
        SimpleNamespace(GoogleGenerativeAIEmbeddings=FakeEmbeddings),
    )
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "settings-only-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    rag._get_embeddings.cache_clear()

    try:
        rag._get_embeddings()
    finally:
        rag._get_embeddings.cache_clear()

    assert calls == [
        {
            "model": "gemini-embedding-001",
            "google_api_key": "settings-only-key",
        }
    ]


def test_google_login_verifies_against_frontend_client_id_when_ids_differ(monkeypatch):
    from app.api.routes import auth

    verified_audiences = []

    class FakeQuery:
        def filter(self, *_conditions):
            return self

        def first(self):
            return None

    class FakeDatabase:
        def query(self, *_entities):
            return FakeQuery()

        def add(self, _entity):
            pass

        def flush(self):
            pass

        def commit(self):
            pass

    def verify_google_credential(_credential, _request, audience):
        verified_audiences.append(audience)
        return {
            "email": "verified@example.com",
            "sub": "google-user-id",
            "email_verified": True,
        }

    monkeypatch.setattr(auth.settings, "GOOGLE_CLIENT_ID", "backend-client")
    monkeypatch.setattr(auth.settings, "VITE_GOOGLE_CLIENT_ID", "frontend-client")
    monkeypatch.setattr(auth.id_token, "verify_oauth2_token", verify_google_credential)
    monkeypatch.setattr(auth, "ensure_personal_organization", lambda *_args: None)
    monkeypatch.setattr(auth, "_create_access_token", lambda *_args: "test-token")

    response = auth.google_login(
        SimpleNamespace(credential="test-credential"),
        FakeDatabase(),
    )

    assert verified_audiences == ["frontend-client"]
    assert response.access_token == "test-token"
