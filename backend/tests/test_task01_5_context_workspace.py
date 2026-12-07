import os
from types import SimpleNamespace

os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-key-at-least-32-characters"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, literal
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import auth as auth_route
from app.api.routes import chat as chat_route
from app.api.routes import projects as projects_route
from app.db import session as db_session
from app.db.base import Base
from app.db.models import (
    AgentRun,
    AgentRunStatus,
    Conversation,
    GitHubRepositorySyncState,
    IntegrationConnection,
    IntegrationProvider,
    IntegrationRepository,
    Project,
    ProjectMember,
    ProjectMemberRole,
    User,
)
from app.main import app
from app.services import engineering_context, rag
from app.services.repository_tools import RepositoryFile


@pytest.fixture()
def workspace_env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    rag.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[auth_route.get_db] = override_db
    monkeypatch.setattr(db_session, "engine", engine)
    monkeypatch.setattr(db_session, "SessionLocal", SessionFactory)
    monkeypatch.setattr(chat_route, "engine", engine)
    monkeypatch.setattr(rag, "engine", engine)
    monkeypatch.setattr(rag, "set_connection_user_id", lambda _conn, _uid: None)
    monkeypatch.setattr(chat_route, "set_connection_user_id", lambda _conn, _uid: None)

    vector = [0.01] * rag.EMBEDDING_DIM
    monkeypatch.setattr(
        rag,
        "_get_embeddings",
        lambda: SimpleNamespace(
            embed_query=lambda q: vector,
            embed_documents=lambda texts: [vector for _ in texts],
        ),
    )
    comparator_type = type(rag.rag_documents.c.embedding_vector.comparator)
    monkeypatch.setattr(comparator_type, "cosine_distance", lambda self, other: literal(0.0))

    yield TestClient(app), SessionFactory

    app.dependency_overrides.clear()


def _register_and_login(client: TestClient, username: str) -> tuple[dict[str, str], int]:
    reg = client.post("/api/auth/register", json={"username": username, "password": "password123"})
    assert reg.status_code == 201
    user_id = reg.json()["id"]
    login = client.post("/api/auth/login", data={"username": username, "password": "password123"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, user_id


def test_revoked_membership_blocks_history_and_attachments_and_manipulated_context(workspace_env):
    client, SessionFactory = workspace_env
    alice_headers, alice_id = _register_and_login(client, "alice_ctx")
    bob_headers, bob_id = _register_and_login(client, "bob_ctx")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    project = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Alpha"},
    ).json()
    project_id = project["id"]

    # Add Bob to Alice's org and project
    with SessionFactory() as db:
        from app.db.models import OrganizationMember

        db.add(OrganizationMember(organization_id=alice_org, user_id=bob_id, role=ProjectMemberRole.MEMBER.value))
        db.add(ProjectMember(project_id=project_id, user_id=bob_id, role=ProjectMemberRole.MEMBER.value))
        db.commit()

    # Bob creates a project conversation
    convo_res = client.post(
        "/api/conversations",
        headers=bob_headers,
        json={"context_type": "project", "project_id": project_id},
    )
    assert convo_res.status_code == 200
    thread_id = convo_res.json()["thread_id"]

    # Bob can read history & attachments while a member
    assert client.get(f"/api/conversations/{thread_id}/messages", headers=bob_headers).status_code == 200
    assert client.get(f"/api/conversations/{thread_id}/files", headers=bob_headers).status_code == 200

    # Revoke Bob's project membership
    with SessionFactory() as db:
        db.query(ProjectMember).filter_by(project_id=project_id, user_id=bob_id).delete()
        db.commit()

    # Bob is now blocked from reading history & attachments even though he owns the conversation
    assert client.get(f"/api/conversations/{thread_id}/messages", headers=bob_headers).status_code == 404
    assert client.get(f"/api/conversations/{thread_id}/files", headers=bob_headers).status_code == 404

    # Manipulated inconsistent conversation context fails closed
    with SessionFactory() as db:
        bad_convo = Conversation(
            thread_id="bad-inconsistent-thread",
            user_id=alice_id,
            name="Tampered",
            context_type="personal",
            project_id=project_id,
        )
        db.add(bad_convo)
        db.commit()
    assert client.get("/api/conversations/bad-inconsistent-thread/messages", headers=alice_headers).status_code == 409


def test_project_document_upload_and_scoped_rag_isolation(workspace_env):
    client, SessionFactory = workspace_env
    alice_headers, alice_id = _register_and_login(client, "alice_rag")
    bob_headers, bob_id = _register_and_login(client, "bob_rag")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    bob_org = client.get("/api/organizations", headers=bob_headers).json()[0]["id"]

    proj_a = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Project A"},
    ).json()["id"]
    proj_b = client.post(
        "/api/projects",
        headers=bob_headers,
        json={"organization_id": bob_org, "name": "Project B"},
    ).json()["id"]

    # Upload real document to Project A
    upload_res = client.post(
        f"/api/projects/{proj_a}/documents/upload",
        headers=alice_headers,
        files={"file": ("architecture.md", b"# Project A Architecture\nUses PostgreSQL and pgvector.", "text/markdown")},
    )
    assert upload_res.status_code == 201
    doc_data = upload_res.json()
    assert doc_data["processing_status"] == "completed"
    assert doc_data["filename"] == "architecture.md"

    # Duplicate checksum rejected with 409
    dup_res = client.post(
        f"/api/projects/{proj_a}/documents/upload",
        headers=alice_headers,
        files={"file": ("architecture_copy.md", b"# Project A Architecture\nUses PostgreSQL and pgvector.", "text/markdown")},
    )
    assert dup_res.status_code == 409

    # Bob cannot upload to Project A
    assert client.post(
        f"/api/projects/{proj_a}/documents/upload",
        headers=bob_headers,
        files={"file": ("evil.txt", b"secret", "text/plain")},
    ).status_code == 404

    # Create conversations for Project A, Project B, and Personal
    thread_a = client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"context_type": "project", "project_id": proj_a},
    ).json()["thread_id"]
    thread_b = client.post(
        "/api/conversations",
        headers=bob_headers,
        json={"context_type": "project", "project_id": proj_b},
    ).json()["thread_id"]
    thread_personal = client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"context_type": "personal"},
    ).json()["thread_id"]

    # Project A retrieval finds Project A's document with attribution
    proj_a_hits = rag.retrieve_scoped_documents(
        "Architecture",
        thread_id=thread_a,
        user_id=alice_id,
        context_type="project",
        project_id=proj_a,
        k=5,
    )
    assert isinstance(proj_a_hits, list)
    assert len(proj_a_hits) == 1
    assert proj_a_hits[0]["metadata"]["source_type"] == "project_document"
    assert proj_a_hits[0]["metadata"]["project_id"] == proj_a
    assert proj_a_hits[0]["metadata"]["source"] == "architecture.md"

    # Project B retrieval CANNOT see Project A's document
    proj_b_hits = rag.retrieve_scoped_documents(
        "Architecture",
        thread_id=thread_b,
        user_id=bob_id,
        context_type="project",
        project_id=proj_b,
        k=5,
    )
    assert proj_b_hits == "No relevant documents found."

    # Personal conversation CANNOT see Project A's document
    personal_hits = rag.retrieve_scoped_documents(
        "Architecture",
        thread_id=thread_personal,
        user_id=alice_id,
        context_type="personal",
        k=5,
    )
    assert personal_hits == "No relevant documents found."


def test_repository_indexing_isolation_and_context_resolution(workspace_env):
    client, SessionFactory = workspace_env
    alice_headers, alice_id = _register_and_login(client, "alice_repo")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    proj_1 = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Repo Proj 1"},
    ).json()["id"]
    proj_2 = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Repo Proj 2"},
    ).json()["id"]

    with SessionFactory() as db:
        conn = IntegrationConnection(
            organization_id=alice_org,
            connected_by=alice_id,
            provider=IntegrationProvider.GITHUB.value,
            external_account_id="100",
            display_name="acme",
            granted_scopes={"metadata": "read"},
            connection_status="active",
            credential_reference="github_app:installation:555",
        )
        db.add(conn)
        db.flush()

        repo_1 = IntegrationRepository(
            integration_connection_id=conn.id,
            project_id=proj_1,
            github_repository_id=9901,
            repository_full_name="acme/core",
            owner="acme",
            name="core",
            default_branch="main",
            is_active=True,
        )
        db.add(repo_1)
        db.flush()

        sync_state = GitHubRepositorySyncState(
            integration_connection_id=conn.id,
            github_repository_id=9901,
            repository_full_name="acme/core",
            owner="acme",
            name="core",
            default_branch="main",
            sync_status="completed",
            issue_count=2,
            pull_request_count=1,
            commit_count=5,
            review_count=1,
        )
        db.add(sync_state)
        db.add(
            AgentRun(
                organization_id=alice_org,
                project_id=proj_1,
                requested_by=alice_id,
                goal="Repository intelligence scan for acme/core",
                status=AgentRunStatus.COMPLETED,
                execution_plan={"type": "repository_intelligence_scan", "repository_id": repo_1.id},
                result={"repository_id": repo_1.id, "commit_sha": "abc123def456", "summary": "Healthy repo", "findings": []},
            )
        )
        db.commit()
        repo_1_id = repo_1.id
        conn_id = conn.id

    # Index snapshot tied to commit SHA
    idx_res = rag.index_repository_snapshot_to_rag(
        project_id=proj_1,
        repository_id=repo_1_id,
        commit_sha="abc123def456",
        files=[RepositoryFile(path="README.md", content="# Core Service\nFastAPI backend.", size_bytes=32)],
        user_id=alice_id,
    )
    assert idx_res["num_chunks"] == 1
    assert idx_res["already_indexed"] is False

    # Re-indexing same commit SHA is idempotent
    idx_repeat = rag.index_repository_snapshot_to_rag(
        project_id=proj_1,
        repository_id=repo_1_id,
        commit_sha="abc123def456",
        files=[RepositoryFile(path="README.md", content="# Core Service\nFastAPI backend.", size_bytes=32)],
        user_id=alice_id,
    )
    assert idx_repeat["already_indexed"] is True

    # Repository cannot be linked via wrong project
    bad_ctx = client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"context_type": "repository", "project_id": proj_2, "repository_id": repo_1_id},
    )
    assert bad_ctx.status_code == 404

    # Valid repository conversation resolves scan + synced activity + repo chunks
    good_ctx = client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"context_type": "repository", "project_id": proj_1, "repository_id": repo_1_id},
    )
    assert good_ctx.status_code == 200
    thread_repo = good_ctx.json()["thread_id"]

    with SessionFactory() as db:
        convo = db.query(Conversation).filter_by(thread_id=thread_repo).one()
        user_obj = db.get(User, alice_id)
        resolved = engineering_context.resolve_conversation_context(db, convo, user_obj)
        assert resolved["type"] == "repository"
        assert resolved["repository_scan"]["commit_sha"] == "abc123def456"
        assert resolved["repository_activity"]["counts"]["commits"] == 5

    repo_hits = rag.retrieve_scoped_documents(
        "Core Service",
        thread_id=thread_repo,
        user_id=alice_id,
        context_type="repository",
        project_id=proj_1,
        repository_id=repo_1_id,
        k=5,
    )
    assert isinstance(repo_hits, list)
    assert repo_hits[0]["metadata"]["source_type"] == "repository_file"
    assert repo_hits[0]["metadata"]["commit_sha"] == "abc123def456"
    assert repo_hits[0]["metadata"]["repository_id"] == repo_1_id

    # Disconnecting the GitHub integration blocks subsequent access safely (409)
    with SessionFactory() as db:
        conn_row = db.get(IntegrationConnection, conn_id)
        conn_row.connection_status = "disconnected"
        db.commit()
    assert client.get(f"/api/conversations/{thread_repo}/messages", headers=alice_headers).status_code == 409


def test_shared_project_member_retrieval_retry_and_general_source_attribution(workspace_env, monkeypatch):
    import sys
    from types import ModuleType

    client, SessionFactory = workspace_env
    alice_headers, alice_id = _register_and_login(client, "alice_shared")
    bob_headers, bob_id = _register_and_login(client, "bob_shared")
    charlie_headers, charlie_id = _register_and_login(client, "charlie_other")

    alice_org = client.get("/api/organizations", headers=alice_headers).json()[0]["id"]
    charlie_org = client.get("/api/organizations", headers=charlie_headers).json()[0]["id"]

    proj_shared = client.post(
        "/api/projects",
        headers=alice_headers,
        json={"organization_id": alice_org, "name": "Shared Project", "key": "SHR"},
    ).json()["id"]
    proj_other = client.post(
        "/api/projects",
        headers=charlie_headers,
        json={"organization_id": charlie_org, "name": "Other Project", "key": "OTH"},
    ).json()["id"]

    # Add Bob as a member of Shared Project
    with SessionFactory() as db:
        db.add(ProjectMember(project_id=proj_shared, user_id=bob_id, role=ProjectMemberRole.MEMBER))
        db.commit()

    # Simulate an initial indexing failure then a successful retry of the same checksum
    should_fail = {"value": True}
    orig_index = projects_route.index_project_document

    def flaky_index(*args, **kwargs):
        if should_fail["value"]:
            raise RuntimeError("transient embedding failure")
        return orig_index(*args, **kwargs)

    monkeypatch.setattr(projects_route, "index_project_document", flaky_index)
    fail_res = client.post(
        f"/api/projects/{proj_shared}/documents/upload",
        headers=alice_headers,
        files={"file": ("shared_arch.md", b"# Shared Architecture\nShared project doc body.\n", "text/markdown")},
    )
    assert fail_res.status_code == 422

    should_fail["value"] = False
    retry_res = client.post(
        f"/api/projects/{proj_shared}/documents/upload",
        headers=alice_headers,
        files={"file": ("shared_arch.md", b"# Shared Architecture\nShared project doc body.\n", "text/markdown")},
    )
    assert retry_res.status_code == 201
    assert retry_res.json()["processing_status"] == "completed"
    assert retry_res.json()["storage_path"].startswith("postgres://rag_documents/projects/")

    # Bob (member of Shared Project, did NOT upload) creates a project conversation and can retrieve + chat with sources
    bob_convo = client.post(
        "/api/conversations",
        headers=bob_headers,
        json={"context_type": "project", "project_id": proj_shared},
    ).json()
    bob_hits = rag.retrieve_scoped_documents(
        "Shared Architecture",
        thread_id=bob_convo["thread_id"],
        user_id=bob_id,
        context_type="project",
        project_id=proj_shared,
        k=5,
    )
    assert isinstance(bob_hits, list)
    assert any(hit["metadata"]["source"] == "shared_arch.md" for hit in bob_hits)

    # Charlie (member of Other Project) is blocked by SQL ProjectMember check even if querying proj_shared directly
    charlie_convo = client.post(
        "/api/conversations",
        headers=charlie_headers,
        json={"context_type": "project", "project_id": proj_other},
    ).json()
    charlie_direct = rag.retrieve_scoped_documents(
        "Shared Architecture",
        thread_id=charlie_convo["thread_id"],
        user_id=charlie_id,
        context_type="project",
        project_id=proj_shared,
        k=5,
    )
    assert charlie_direct == "No relevant documents found."

    # General chat (non-specialist) persists and returns sources for project documents
    monkeypatch.setattr(chat_route, "validate_user_input", lambda value: value.strip())
    monkeypatch.setattr(chat_route, "contains_jailbreak", lambda _text: False)
    monkeypatch.setattr(chat_route, "sanitize_assistant_output", lambda text: text)
    monkeypatch.setattr(engineering_context, "contains_jailbreak", lambda _text: False)

    class FakeGeneralAgent:
        def invoke(self, _state, config):
            return {"messages": [SimpleNamespace(type="ai", content="Here is the architecture summary.")]}

    agent_module = ModuleType("app.services.agent")
    setattr(agent_module, "get_agent", lambda _model: FakeGeneralAgent())
    monkeypatch.setitem(sys.modules, "app.services.agent", agent_module)

    chat_res = client.post(
        "/api/chat",
        headers=bob_headers,
        json={"thread_id": bob_convo["thread_id"], "message": "Summarize the shared architecture"},
    )
    assert chat_res.status_code == 200
    sources = chat_res.json()["metadata"]["sources"]
    assert any(src["type"] == "project_document" and src["label"] == "shared_arch.md" for src in sources)


