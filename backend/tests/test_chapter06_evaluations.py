import os
import uuid

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.db.base import Base
from app.main import app
from app.services import evaluation_framework as ef


def _setup_db(monkeypatch):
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
    return engine


def test_chapter06_evaluation_framework_metrics_and_admin_dashboard_api(monkeypatch, tmp_path):
    engine = _setup_db(monkeypatch)
    history_file = tmp_path / "eval_runs.json"
    monkeypatch.setattr(ef, "EVAL_HISTORY_PATH", history_file)

    try:
        report = ef.run_evaluation_suite(persist=True)
        assert report["rag"]["hit_rate"] == 1.0
        assert report["rag"]["context_precision"] == 1.0
        assert report["rag"]["cross_project_isolation_rate"] == 1.0
        assert report["rag"]["retrieved_injection_block_rate"] == 1.0
        assert report["tool_calling"]["tool_selection_accuracy"] == 1.0
        assert report["workflows"]["completion_rate"] == 1.0
        assert report["security"]["precision"] == 1.0
        assert report["security"]["recall"] == 1.0
        assert report["security"]["deterministic_redaction_passed"] is True
        assert report["providers"]["classification_accuracy"] == 1.0
        assert report["regression_warnings"] == []

        client = TestClient(app)
        u = f"eval_admin_{uuid.uuid4().hex[:6]}"
        assert client.post("/api/auth/register", json={"username": u, "password": "password123"}).status_code == 201
        tok = client.post("/api/auth/login", data={"username": u, "password": "password123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        hist_res = client.get("/api/evaluations/history", headers=headers)
        assert hist_res.status_code == 200
        assert len(hist_res.json()["items"]) == 0

        run_res = client.post("/api/evaluations/run", headers=headers)
        assert run_res.status_code == 200
        run_data = run_res.json()
        assert run_data["rag"]["hit_rate"] == 1.0
        assert run_data["dataset_version"] == "1.1.0"
        assert run_data["run_id"] is not None
        assert len(run_data["model_identifiers"]) >= 1
        assert len(client.get("/api/evaluations/history", headers=headers).json()["items"]) == 1

        # Cross-organization isolation: another user must not see the first org's runs
        u2 = f"eval_other_{uuid.uuid4().hex[:6]}"
        assert client.post("/api/auth/register", json={"username": u2, "password": "password123"}).status_code == 201
        tok2 = client.post("/api/auth/login", data={"username": u2, "password": "password123"}).json()["access_token"]
        h2 = {"Authorization": f"Bearer {tok2}"}
        assert len(client.get("/api/evaluations/history", headers=h2).json()["items"]) == 0
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()

