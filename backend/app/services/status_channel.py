from __future__ import annotations

import queue
from contextvars import ContextVar, Token
from typing import Any

_STATUS_QUEUE: ContextVar[queue.SimpleQueue[tuple[str, dict[str, Any]]] | None] = ContextVar(
    "pagetrail_status_queue",
    default=None,
)


def attach_status_queue(
    event_queue: queue.SimpleQueue[tuple[str, dict[str, Any]]],
) -> Token[queue.SimpleQueue[tuple[str, dict[str, Any]]] | None]:
    return _STATUS_QUEUE.set(event_queue)


def detach_status_queue(
    token: Token[queue.SimpleQueue[tuple[str, dict[str, Any]]] | None],
) -> None:
    _STATUS_QUEUE.reset(token)


def emit_status_event(event_name: str, payload: dict[str, Any]) -> None:
    """Push a real-time SSE status/routing event for the current request if streaming."""
    event_queue = _STATUS_QUEUE.get()
    if event_queue is not None:
        event_queue.put((event_name, payload))

