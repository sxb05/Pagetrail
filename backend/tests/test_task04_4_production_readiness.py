import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import guardrails


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_production_refuses_startup_when_guardrails_disabled_or_unconfigured(monkeypatch):
    monkeypatch.setenv("PAGETRAIL_ENV", "production")
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "disabled")
    with pytest.raises(guardrails.GuardrailsUnavailableError, match="disabled"):
        guardrails.validate_production_guardrails_config()

    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_MODE", "remote")
    monkeypatch.setenv("PAGETRAIL_GUARDRAILS_PROVIDER", "cloudflare")
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.setattr(guardrails.settings, "CLOUDFLARE_ACCOUNT_ID", None)
    monkeypatch.setattr(guardrails.settings, "CLOUDFLARE_API_TOKEN", None)
    with pytest.raises(guardrails.GuardrailsUnavailableError, match="CLOUDFLARE"):
        guardrails.validate_production_guardrails_config()

    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-123")
    cfg = guardrails.validate_production_guardrails_config()
    assert cfg == {"mode": "remote", "provider": "cloudflare"}


def test_production_dockerfile_and_requirements_exclude_heavy_local_ml():
    reqs = "\n".join(
        line
        for line in (REPO_ROOT / "backend" / "requirements-prod.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    for heavy_pkg in (
        "guardrails-ai-detect-jailbreak",
        "guardrails-ai-detect-pii",
        "torch",
        "transformers",
        "spacy",
        "presidio-",
    ):
        assert heavy_pkg not in reqs

    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "requirements-prod.txt" in dockerfile
    assert "PAGETRAIL_GUARDRAILS_MODE=remote" in dockerfile
    assert "PAGETRAIL_GUARDRAILS_PROVIDER=cloudflare" in dockerfile
    assert "--workers 1" in dockerfile

    render_yaml = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in render_yaml
    assert "healthCheckPath: /api/health" in render_yaml
    assert "PAGETRAIL_GUARDRAILS_MODE" in render_yaml
    assert "PAGETRAIL_GUARDRAILS_PROVIDER" in render_yaml
