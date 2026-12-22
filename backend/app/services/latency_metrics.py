from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("pagetrail.latency")

_CURRENT_TRACKER: ContextVar[LatencyTracker | None] = ContextVar(
    "pagetrail_latency_tracker",
    default=None,
)

_HISTORY_LOCK = threading.Lock()
_RECENT_SUMMARIES: deque[dict[str, Any]] = deque(maxlen=200)
_PROCESS_START_MONOTONIC = time.monotonic()


@dataclass
class LatencyTracker:
    """Request-scoped monotonic latency & telemetry tracker (no PII/prompt content)."""

    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    endpoint: str = "/api/chat/stream"
    started_at: float = field(default_factory=time.monotonic)
    stages_ms: dict[str, float] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    ttft_ms: float | None = None
    final_sse_ms: float | None = None
    total_duration_ms: float | None = None
    provider: str | None = None
    selected_model: str | None = None
    model_attempt_count: int = 0
    fallback_duration_ms: float = 0.0
    token_usage: dict[str, int] = field(default_factory=dict)
    is_cold_start: bool = False

    def record_stage(self, stage: str, duration_ms: float) -> None:
        self.stages_ms[stage] = round(self.stages_ms.get(stage, 0.0) + duration_ms, 2)

    def increment(self, key: str, amount: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + amount

    def mark_first_token(self) -> None:
        if self.ttft_ms is None:
            self.ttft_ms = round((time.monotonic() - self.started_at) * 1000.0, 2)

    def mark_final_sse(self) -> None:
        self.final_sse_ms = round((time.monotonic() - self.started_at) * 1000.0, 2)

    def finalize(self) -> dict[str, Any]:
        if self.total_duration_ms is None:
            self.total_duration_ms = round((time.monotonic() - self.started_at) * 1000.0, 2)
        guardrail_ms = round(
            sum(
                v
                for k, v in self.stages_ms.items()
                if k.startswith(("guardrail_", "cloudflare_", "remote_guardrail_"))
                or k in {"pii_redaction", "jailbreak_check"}
            ),
            2,
        )
        retrieval_ms = round(
            sum(
                v
                for k, v in self.stages_ms.items()
                if k in {"rag_retrieval", "embedding_generation", "planned_retrieval", "project_context", "user_work_context"}
            ),
            2,
        )
        tool_ms = round(self.stages_ms.get("tool_execution", 0.0), 2)
        summary = {
            "request_id": self.request_id,
            "endpoint": self.endpoint,
            "total_duration_ms": self.total_duration_ms,
            "ttft_ms": self.ttft_ms,
            "final_sse_ms": self.final_sse_ms,
            "provider": self.provider,
            "selected_model": self.selected_model,
            "model_attempt_count": self.model_attempt_count,
            "fallback_duration_ms": round(self.fallback_duration_ms, 2),
            "retrieval_duration_ms": retrieval_ms,
            "guardrail_duration_ms": guardrail_ms,
            "tool_duration_ms": tool_ms,
            "token_usage": dict(self.token_usage),
            "stages_ms": dict(self.stages_ms),
            "counters": dict(self.counters),
            "is_cold_start": self.is_cold_start,
            "process_uptime_s": round(time.monotonic() - _PROCESS_START_MONOTONIC, 2),
        }
        with _HISTORY_LOCK:
            _RECENT_SUMMARIES.append(summary)
        logger.info("chat_latency_summary %s", summary)
        return summary


def get_latency_tracker() -> LatencyTracker | None:
    return _CURRENT_TRACKER.get()


def attach_latency_tracker(tracker: LatencyTracker):
    return _CURRENT_TRACKER.set(tracker)


def detach_latency_tracker(token) -> None:
    try:
        _CURRENT_TRACKER.reset(token)
    except ValueError:
        _CURRENT_TRACKER.set(None)


@contextmanager
def measure_stage(stage: str):
    tracker = _CURRENT_TRACKER.get()
    if tracker is None:
        yield
        return
    t0 = time.monotonic()
    try:
        yield
    finally:
        tracker.record_stage(stage, (time.monotonic() - t0) * 1000.0)


def get_recent_latency_summaries(limit: int = 50) -> list[dict[str, Any]]:
    with _HISTORY_LOCK:
        items = list(_RECENT_SUMMARIES)
    return items[-limit:]


def clear_latency_history() -> None:
    with _HISTORY_LOCK:
        _RECENT_SUMMARIES.clear()

