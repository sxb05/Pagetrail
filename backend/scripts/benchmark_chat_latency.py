from __future__ import annotations

import ctypes
import os
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-characters")

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import chat as chat_routes
from app.api.routes.auth import get_db
from app.db.base import Base
from app.main import app
from app.services import agent as agent_svc
from app.services import guardrails, llm_providers
from app.services.latency_metrics import clear_latency_history, get_recent_latency_summaries


def get_process_rss_mb() -> float:
    """Return current process RSS in MiB (Windows-safe ctypes + psutil fallback)."""
    try:
        import psutil

        return round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    except Exception:
        pass

    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024 * 1024), 2)
    return 0.0


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def run_benchmark() -> None:
    rss_boot = get_process_rss_mb()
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

    app.dependency_overrides[get_db] = override_db

    class _BenchmarkAgent:
        def stream(self, graph_input, config=None, stream_mode=None):
            workflow = graph_input.get("workflow", "general")
            node = "specialist_response" if workflow != "general" else "chatbot"
            text = f"Verified {workflow} response."
            yield ("messages", (AIMessage(content=text[:10]), {"langgraph_node": node}))
            yield ("messages", (AIMessage(content=text[10:]), {"langgraph_node": node}))
            yield ("values", {"messages": [AIMessage(content=text)]})

    orig_get_agent = agent_svc.get_agent
    orig_retrieve = chat_routes.retrieve_scoped_documents
    agent_svc.get_agent = lambda _m: _BenchmarkAgent()
    chat_routes.retrieve_scoped_documents = lambda *a, **kw: [
        {"content": "Indexed project architecture excerpt.", "metadata": {"source": "README.md", "source_type": "project_document"}}
    ]

    try:
        client = TestClient(app)
        username = f"bench_{uuid.uuid4().hex[:8]}"
        client.post("/api/auth/register", json={"username": username, "password": "password123"})
        token = client.post("/api/auth/login", data={"username": username, "password": "password123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        org_id = client.post("/api/organizations", json={"name": "Bench Org"}, headers=headers).json()["id"]
        proj_id = client.post("/api/projects", json={"organization_id": org_id, "name": "Bench Project"}, headers=headers).json()["id"]

        personal_thread = client.post("/api/conversations", json={"name": "Personal"}, headers=headers).json()["thread_id"]
        project_thread = client.post("/api/conversations", json={"name": "Project", "context_type": "project", "project_id": proj_id}, headers=headers).json()["thread_id"]

        clear_latency_history()

        scenarios = [
            ("simple_cold", personal_thread, "Explain how FastAPI dependency injection works."),
            ("simple_warm_1", personal_thread, "Explain how FastAPI dependency injection works in brief."),
            ("rag_question", personal_thread, "Summarize the uploaded architecture document."),
            ("project_intelligence", project_thread, "What tasks are blocked or assigned to me?"),
            ("engineering_investigation", project_thread, "Investigate database session and identity propagation."),
            ("tool_calling_prompt", project_thread, "Inspect repository files for session handling."),
        ]

        results = []
        for label, tid, msg in scenarios:
            t0 = time.monotonic()
            resp = client.post("/api/chat/stream", json={"thread_id": tid, "message": msg}, headers=headers)
            wall_ms = round((time.monotonic() - t0) * 1000.0, 2)
            assert resp.status_code == 200
            summary = get_recent_latency_summaries(limit=1)[-1]
            results.append((label, wall_ms, summary["ttft_ms"], summary["total_duration_ms"], summary["guardrail_duration_ms"]))

        rss_after_cold_and_warm = get_process_rss_mb()

        def _concurrent_call(idx: int):
            c = TestClient(app)
            t0 = time.monotonic()
            r = c.post(
                "/api/chat/stream",
                json={"thread_id": personal_thread, "message": f"Concurrent latency probe {idx}"},
                headers=headers,
            )
            assert r.status_code == 200
            return round((time.monotonic() - t0) * 1000.0, 2)

        with ThreadPoolExecutor(max_workers=4) as pool:
            concurrent_walls = list(pool.map(_concurrent_call, range(4)))

        warm_totals = [r[3] for r in results[1:]]
        warm_ttfts = [r[2] for r in results[1:] if r[2] is not None]

        print(f"rss_boot_mb={rss_boot} rss_after_ml_mb={rss_after_cold_and_warm}")
        print(f"guardrails_stats={guardrails.get_guardrails_stats()} provider_cache={llm_providers.get_provider_model_cache_stats()}")
        for row in results:
            print(f"scenario={row[0]} wall_ms={row[1]} ttft_ms={row[2]} total_ms={row[3]} guardrail_ms={row[4]}")
        print(
            f"warm_median_total_ms={round(statistics.median(warm_totals), 2)} "
            f"warm_p95_total_ms={_percentile(warm_totals, 95)} "
            f"warm_median_ttft_ms={round(statistics.median(warm_ttfts), 2)} "
            f"warm_p95_ttft_ms={_percentile(warm_ttfts, 95)}"
        )
        print(f"concurrent_4_wall_ms={concurrent_walls}")
    finally:
        agent_svc.get_agent = orig_get_agent
        chat_routes.retrieve_scoped_documents = orig_retrieve
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


if __name__ == "__main__":
    run_benchmark()
