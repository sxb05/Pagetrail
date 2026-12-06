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
