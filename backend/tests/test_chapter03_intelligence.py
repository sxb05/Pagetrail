import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.auth import get_db
from app.db import session as db_session
from app.db.base import Base
from app.db.models import (
    AgentApproval,
    MeetingNote,
    ProjectMember,
    ProjectMemberRole,
    Task,
    TaskDependency,
    TaskPriority,
    TaskStatus,
    User,
)
from app.db.session import SessionLocal
from app.main import app
from app.services.engineering_intent import classify_project_intent


@pytest.fixture(autouse=True)
def isolated_sqlite_db(monkeypatch):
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

    monkeypatch.setattr(db_session, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(sys.modules[__name__], "SessionLocal", TestingSessionLocal)
    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_db
    try:
        yield TestingSessionLocal
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
        engine.dispose()


def _register_and_login(client: TestClient, username: str) -> tuple[dict[str, str], int]:
    unique_username = f"{username}_{uuid.uuid4().hex[:8]}"
    res = client.post("/api/auth/register", json={"username": unique_username, "password": "password123"})
    assert res.status_code == 201
    login_res = client.post("/api/auth/login", data={"username": unique_username, "password": "password123"})
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    with SessionLocal() as db:
        user = db.query(User).filter(User.username == unique_username).one()
        return headers, user.id


def test_chapter03_project_understanding_personal_work_meetings_reconciliation_and_isolation():
    client = TestClient(app)
    headers_a, user_a_id = _register_and_login(client, "ch03_owner")
    headers_b, user_b_id = _register_and_login(client, "ch03_outsider")

    org_res = client.post("/api/organizations", json={"name": f"Ch03 Org {uuid.uuid4().hex[:8]}"}, headers=headers_a)
    assert org_res.status_code == 201
    org_id = org_res.json()["id"]

    proj_res = client.post(
        "/api/projects",
        json={"organization_id": org_id, "name": "Pagetrail Core", "description": "FastAPI backend"},
        headers=headers_a,
    )
    assert proj_res.status_code == 201
    project_id = proj_res.json()["id"]

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        t1 = Task(
            project_id=project_id,
            title="Implement session pooling",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            assignee_id=user_a_id,
            created_by=user_a_id,
            due_date=now - timedelta(days=1),
        )
        t2 = Task(
            project_id=project_id,
            title="Configure RLS policies",
            status=TaskStatus.BLOCKED,
            priority=TaskPriority.URGENT,
            assignee_id=user_a_id,
            created_by=user_a_id,
        )
        db.add_all([t1, t2])
        db.flush()
        db.add(TaskDependency(project_id=project_id, task_id=t1.id, depends_on_task_id=t2.id))
        db.add(
            MeetingNote(
                project_id=project_id,
                created_by=user_a_id,
                title="Architecture Sync",
                meeting_date=now,
                raw_content=(
                    "Decision: Keep Alembic as migration authority\n"
                    "Action item: Implement session pooling @ch03_owner 2026-12-20\n"
                    "Action item: Add voice composer fallback\n"
                    "Blocker: Waiting for RLS test database\n"
                ),
            )
        )
        db.commit()

    # 1. Project understanding + confirmation
    u_res = client.get(f"/api/projects/{project_id}/intelligence/understanding", headers=headers_a)
    assert u_res.status_code == 200
    u_data = u_res.json()
    assert u_data["evidence"]["task_count"] == 2
    assert u_data["evidence"]["blocked_task_count"] == 1
    assert u_data["evidence"]["overdue_task_count"] == 1
    assert u_data["freshness"]["is_stale"] is False

    c_res = client.post(
        f"/api/projects/{project_id}/intelligence/understanding/confirm",
        json={"category": "decision", "statement": "PostgreSQL + pgvector is primary store."},
        headers=headers_a,
    )
    assert c_res.status_code == 200
    assert c_res.json()["confirmed_by"].startswith("ch03_owner")

    # 2. User work profile & personal workspace
    w_res = client.get(f"/api/projects/{project_id}/intelligence/personal-workspace", headers=headers_a)
    assert w_res.status_code == 200
    w_data = w_res.json()
    assert len(w_data["active_tasks"]) == 2
    assert len(w_data["overdue_tasks"]) == 1
    assert len(w_data["blocked_tasks"]) == 1
    assert len(w_data["blocking_dependencies"]) == 1

    # 3. Meeting intelligence + review
    m_res = client.get(f"/api/projects/{project_id}/intelligence/meetings", headers=headers_a)
    assert m_res.status_code == 200
    m_data = m_res.json()
    assert m_data["total_extracted_items"] >= 4
    note_id = m_data["notes"][0]["id"]
    first_item_id = m_data["notes"][0]["items"][0]["item_id"]

    rev_res = client.post(
        f"/api/projects/{project_id}/intelligence/meetings/{note_id}/items/{first_item_id}/review",
        json={"review_status": "confirmed"},
        headers=headers_a,
    )
    assert rev_res.status_code == 200
    assert rev_res.json()["review_status"] == "confirmed"

    # 4. Task reconciliation & reports
    rec_res = client.get(f"/api/projects/{project_id}/intelligence/reconciliation", headers=headers_a)
    assert rec_res.status_code == 200
    classifications = {f["classification"] for f in rec_res.json()["findings"]}
    assert "dependency_conflict" in classifications
    assert "blocker" in classifications

    rep_res = client.get(f"/api/projects/{project_id}/intelligence/reports/project", headers=headers_a)
    assert rep_res.status_code == 200
    assert rep_res.json()["report_type"] == "project"

    prep_res = client.get(f"/api/projects/{project_id}/intelligence/reports/personal", headers=headers_a)
    assert prep_res.status_code == 200
    assert prep_res.json()["report_type"] == "personal"

    # 5. Cross-project authorization isolation
    for path in (
        f"/api/projects/{project_id}/intelligence/understanding",
        f"/api/projects/{project_id}/intelligence/personal-workspace",
        f"/api/projects/{project_id}/intelligence/meetings",
        f"/api/projects/{project_id}/intelligence/reconciliation",
        f"/api/projects/{project_id}/intelligence/reports/project",
        f"/api/projects/{project_id}/operations",
    ):
        denied = client.get(path, headers=headers_b)
        assert denied.status_code in {403, 404}


def test_chapter03_human_approved_operations_idempotency_permissions_and_expiry():
    client = TestClient(app)
    headers_owner, _ = _register_and_login(client, "ch03_mgr")
    headers_member, member_id = _register_and_login(client, "ch03_dev")

    org_id = client.post("/api/organizations", json={"name": f"Ops Org {uuid.uuid4().hex[:8]}"}, headers=headers_owner).json()["id"]
    project_id = client.post(
        "/api/projects",
        json={"organization_id": org_id, "name": "Ops Project"},
        headers=headers_owner,
    ).json()["id"]

    with SessionLocal() as db:
        db.add(
            ProjectMember(
                project_id=project_id,
                user_id=member_id,
                role=ProjectMemberRole.MEMBER,
            )
        )
        db.commit()

    # Propose with idempotency key
    prop1 = client.post(
        f"/api/projects/{project_id}/operations/propose",
        json={
            "action_type": "create_task",
            "action_payload": {"title": "Ship Chapter 03", "priority": "high", "assignee_id": member_id},
            "idempotency_key": "idem-task-1",
        },
        headers=headers_member,
    )
    assert prop1.status_code == 200
    approval_id = prop1.json()["approval_id"]

    # Idempotent replay returns same approval
    prop2 = client.post(
        f"/api/projects/{project_id}/operations/propose",
        json={
            "action_type": "create_task",
            "action_payload": {"title": "Ship Chapter 03", "priority": "high", "assignee_id": member_id},
            "idempotency_key": "idem-task-1",
        },
        headers=headers_member,
    )
    assert prop2.status_code == 200
    assert prop2.json()["approval_id"] == approval_id

    # Non-manager member cannot approve
    forbidden = client.post(
        f"/api/projects/{project_id}/operations/{approval_id}/decide",
        json={"approve": True},
        headers=headers_member,
    )
    assert forbidden.status_code == 403

    # Manager approves -> executes once
    approved = client.post(
        f"/api/projects/{project_id}/operations/{approval_id}/decide",
        json={"approve": True, "decision_note": "Looks good"},
        headers=headers_owner,
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["result"]["verified"] is True

    # Duplicate approval rejected
    dup = client.post(
        f"/api/projects/{project_id}/operations/{approval_id}/decide",
        json={"approve": True},
        headers=headers_owner,
    )
    assert dup.status_code == 409

    # Expired proposal rejected
    prop_exp = client.post(
        f"/api/projects/{project_id}/operations/propose",
        json={"action_type": "create_task", "action_payload": {"title": "Expired Task"}},
        headers=headers_owner,
    )
    exp_id = prop_exp.json()["approval_id"]
    with SessionLocal() as db:
        row = db.get(AgentApproval, exp_id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()

    exp_res = client.post(
        f"/api/projects/{project_id}/operations/{exp_id}/decide",
        json={"approve": True},
        headers=headers_owner,
    )
    assert exp_res.status_code == 409


def test_chapter03_conversational_intents_and_integration_foundation():
    assert classify_project_intent("What should I work on today?") == "user_work"
    assert classify_project_intent("What did we decide in the last meeting?") == "meeting_intelligence"
    assert classify_project_intent("Which tasks are waiting on another task?") == "blocker_dependency"
    assert classify_project_intent("Summarize the current project status.") == "project_report"
    assert classify_project_intent("Create a task proposal from yesterday's meeting") == "operation_proposal"

    client = TestClient(app)
    headers, _ = _register_and_login(client, "ch03_integ")
    res = client.get("/api/integrations/providers", headers=headers)
    assert res.status_code == 200
    providers = {p["provider"]: p for p in res.json()["providers"]}
    assert {"github", "google_calendar", "gmail", "slack", "outlook", "teams"} <= set(providers)
    assert providers["github"]["access_mode"] == "read_only"


def test_conversation_rename_and_owner_isolation():
    client = TestClient(app)
    headers_owner, _ = _register_and_login(client, "ch03_ren_owner")
    headers_other, _ = _register_and_login(client, "ch03_ren_other")

    convo = client.post("/api/conversations", json={"context_type": "personal"}, headers=headers_owner)
    assert convo.status_code == 200
    thread_id = convo.json()["thread_id"]

    renamed = client.patch(
        f"/api/conversations/{thread_id}",
        json={"name": "  DB Session Audit  "},
        headers=headers_owner,
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "DB Session Audit"

    denied = client.patch(
        f"/api/conversations/{thread_id}",
        json={"name": "Hijacked"},
        headers=headers_other,
    )
    assert denied.status_code == 404


def test_chapter03_hardening_payload_tampering_revoked_member_and_cross_project_boundaries():
    import uuid
    client = TestClient(app)
    headers_mgr, _ = _register_and_login(client, "ch03_hard_mgr")
    headers_dev, dev_id = _register_and_login(client, "ch03_hard_dev")
    headers_outsider, outsider_id = _register_and_login(client, "ch03_hard_out")

    org_id = client.post(
        "/api/organizations",
        json={"name": f"Hardening Org {uuid.uuid4().hex[:8]}"},
        headers=headers_mgr,
    ).json()["id"]
    proj_a = client.post(
        "/api/projects",
        json={"organization_id": org_id, "name": "Project A"},
        headers=headers_mgr,
    ).json()["id"]
    proj_b = client.post(
        "/api/projects",
        json={"organization_id": org_id, "name": "Project B"},
        headers=headers_mgr,
    ).json()["id"]

    with SessionLocal() as db:
        db.add(ProjectMember(project_id=proj_a, user_id=dev_id, role=ProjectMemberRole.MEMBER))
        db.commit()

    # 1. Cannot propose operation assigning a non-member (outsider)
    bad_assignee = client.post(
        f"/api/projects/{proj_a}/operations/propose",
        json={"action_type": "create_task", "action_payload": {"title": "Bad", "assignee_id": outsider_id}},
        headers=headers_mgr,
    )
    assert bad_assignee.status_code == 422

    # 2. Tampered approval payload fails integrity check at execution time
    prop = client.post(
        f"/api/projects/{proj_a}/operations/propose",
        json={"action_type": "create_task", "action_payload": {"title": "Original Task", "assignee_id": dev_id}},
        headers=headers_mgr,
    )
    assert prop.status_code == 200
    approval_id = prop.json()["approval_id"]

    with SessionLocal() as db:
        row = db.get(AgentApproval, approval_id)
        assert row is not None
        tampered = dict(row.action_payload)
        tampered["title"] = "Tampered Task"
        row.action_payload = tampered
        db.commit()

    tampered_res = client.post(
        f"/api/projects/{proj_a}/operations/{approval_id}/decide",
        json={"approve": True},
        headers=headers_mgr,
    )
    assert tampered_res.status_code == 409

    # 3. Cross-project approval attempt is denied (404)
    cross_res = client.post(
        f"/api/projects/{proj_b}/operations/{approval_id}/decide",
        json={"approve": True},
        headers=headers_mgr,
    )
    assert cross_res.status_code == 404

    # 4. Revoked member re-validation at execution time
    prop2 = client.post(
        f"/api/projects/{proj_a}/operations/propose",
        json={"action_type": "create_task", "action_payload": {"title": "Revoked Member Task", "assignee_id": dev_id}},
        headers=headers_mgr,
    )
    assert prop2.status_code == 200
    approval2_id = prop2.json()["approval_id"]

    with SessionLocal() as db:
        db.query(ProjectMember).filter_by(project_id=proj_a, user_id=dev_id).delete()
        db.commit()

    revoked_res = client.post(
        f"/api/projects/{proj_a}/operations/{approval2_id}/decide",
        json={"approve": True},
        headers=headers_mgr,
    )
    assert revoked_res.status_code == 422
    assert headers_dev is not None


