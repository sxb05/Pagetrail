from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any


class FailureCategory(str, Enum):
    RATE_LIMIT = "rate_limit"
    SERVICE_UNAVAILABLE = "service_unavailable"
    SERVER_ERROR = "server_error"
    CONNECTION_ERROR = "connection_error"
    TIMEOUT = "timeout"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_UNAVAILABLE = "model_unavailable"
    AUTH_ERROR = "auth_error"
    QUOTA_EXHAUSTED = "quota_exhausted"
    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED_FEATURE = "unsupported_feature"
    CONTEXT_LENGTH_EXCEEDED = "context_length_exceeded"
    TOOL_INCOMPATIBLE = "tool_incompatible"
    SAFETY_REJECTION = "safety_rejection"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ClassifiedFailure:
    category: FailureCategory
    retryable: bool
    account_wide: bool = False
    mark_model_unavailable: bool = False
    safe_message: str = "Model request failed."


def _extract_status_code(exc: Exception) -> int | None:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    response = getattr(exc, "response", None)
    if response is not None:
        status = getattr(response, "status_code", None)
        if isinstance(status, int) and 100 <= status <= 599:
            return status
    return None


def classify_llm_error(exc: Exception) -> ClassifiedFailure:
    """Classify provider/model exceptions without inspecting or leaking secrets."""
    status_code = _extract_status_code(exc)
    exc_name = type(exc).__name__.lower()
    message = str(exc).lower()

    # Non-retryable safety / policy / context-length / malformed-request checks first
    if any(tok in message for tok in ("safety", "content filter", "content_policy", "blocked by safety", "recitation")):
        return ClassifiedFailure(
            category=FailureCategory.SAFETY_REJECTION,
            retryable=False,
            safe_message="The request was declined by model safety checks.",
        )

    if any(tok in message for tok in ("context length", "maximum context", "too many tokens", "token limit exceeded", "prompt is too long")):
        return ClassifiedFailure(
            category=FailureCategory.CONTEXT_LENGTH_EXCEEDED,
            retryable=False,
            safe_message="The conversation or prompt exceeds the model context limit.",
        )

    # Account-wide auth / quota errors: skip remaining models on the same provider
    if status_code in {401, 403} or any(
        tok in exc_name or tok in message
        for tok in ("unauthenticated", "permissiondenied", "invalid api key", "incorrect api key", "invalid_api_key", "authentication failed")
    ):
        return ClassifiedFailure(
            category=FailureCategory.AUTH_ERROR,
            retryable=True,
            account_wide=True,
            safe_message="Provider authentication failed.",
        )

    if any(
        tok in message
        for tok in ("insufficient_quota", "quota exceeded", "billing", "neuron", "daily limit", "credit balance")
    ):
        return ClassifiedFailure(
            category=FailureCategory.QUOTA_EXHAUSTED,
            retryable=True,
            account_wide=True,
            safe_message="Provider account quota exhausted.",
        )

    # Tool incompatibility / unsupported feature
    if any(tok in message for tok in ("tool calling is not supported", "function calling is not supported", "does not support tools", "unsupported tool")):
        return ClassifiedFailure(
            category=FailureCategory.TOOL_INCOMPATIBLE,
            retryable=True,
            mark_model_unavailable=True,
            safe_message="Model does not support required tool calling.",
        )

    # Model-specific unavailability
    if status_code == 404 or any(
        tok in exc_name or tok in message
        for tok in ("notfound", "model not found", "is not found for api version", "model_not_found", "deprecated", "decommissioned")
    ):
        return ClassifiedFailure(
            category=FailureCategory.MODEL_NOT_FOUND,
            retryable=True,
            mark_model_unavailable=True,
            safe_message="Requested model is unavailable.",
        )

    # Rate limit (429) — model-specific; another Gemini model or external provider may succeed
    if status_code == 429 or any(
        tok in exc_name or tok in message
        for tok in ("resourceexhausted", "rate limit", "rate_limit", "too many requests", "429")
    ):
        return ClassifiedFailure(
            category=FailureCategory.RATE_LIMIT,
            retryable=True,
            safe_message="Model rate limit reached.",
        )

    # Timeout / connection failures
    if isinstance(exc, TimeoutError) or any(
        tok in exc_name or tok in message
        for tok in ("timeout", "timed out", "deadlineexceeded", "readtimeout", "connecttimeout")
    ):
        return ClassifiedFailure(
            category=FailureCategory.TIMEOUT,
            retryable=True,
            safe_message="Model request timed out.",
        )

    if any(
        tok in exc_name or tok in message
        for tok in ("connecterror", "connection error", "connection reset", "network", "dns", "remoteprotocolerror")
    ):
        return ClassifiedFailure(
            category=FailureCategory.CONNECTION_ERROR,
            retryable=True,
            safe_message="Network connection to model provider failed.",
        )

    # Temporary overload / 5xx
    if status_code == 503 or any(tok in exc_name or tok in message for tok in ("serviceunavailable", "overloaded", "503", "temporarily unavailable")):
        return ClassifiedFailure(
            category=FailureCategory.SERVICE_UNAVAILABLE,
            retryable=True,
            safe_message="Model service temporarily unavailable.",
        )

    if (status_code is not None and 500 <= status_code <= 599) or any(
        tok in exc_name or tok in message for tok in ("internalservererror", "badgateway", "500", "502", "504")
    ):
        return ClassifiedFailure(
            category=FailureCategory.SERVER_ERROR,
            retryable=True,
            safe_message="Model provider encountered a server error.",
        )

    # Invalid request (400) — non-retryable
    if status_code == 400 or "invalidargument" in exc_name or "invalid_request" in message:
        return ClassifiedFailure(
            category=FailureCategory.INVALID_REQUEST,
            retryable=False,
            safe_message="The model rejected the request as invalid.",
        )

    return ClassifiedFailure(
        category=FailureCategory.UNKNOWN,
        retryable=True,
        safe_message="Model invocation failed.",
    )


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class _BreakerSlot:
    failures: int = 0
    state: CircuitState = CircuitState.CLOSED
    opened_at: float = 0.0
    half_open_in_flight: bool = False


class CircuitBreakerRegistry:
    """In-process per-model and per-provider circuit breaker.

    Note: State is process-local (each Uvicorn/Gunicorn worker maintains its own
    health counters). This avoids adding Redis or external state dependencies.
    """

    def __init__(self, *, threshold: int = 3, recovery_seconds: float = 60.0) -> None:
        self._threshold = max(1, threshold)
        self._recovery_seconds = max(1.0, recovery_seconds)
        self._lock = threading.Lock()
        self._slots: dict[str, _BreakerSlot] = {}

    def configure(self, *, threshold: int, recovery_seconds: float) -> None:
        with self._lock:
            self._threshold = max(1, threshold)
            self._recovery_seconds = max(1.0, recovery_seconds)

    def reset(self) -> None:
        with self._lock:
            self._slots.clear()

    def _slot(self, key: str) -> _BreakerSlot:
        slot = self._slots.get(key)
        if slot is None:
            slot = _BreakerSlot()
            self._slots[key] = slot
        return slot

    def allow_request(self, provider: str, model_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            for key in (f"provider:{provider}", f"model:{provider}:{model_id}"):
                slot = self._slots.get(key)
                if slot is None or slot.state == CircuitState.CLOSED:
                    continue
                if slot.state == CircuitState.OPEN:
                    if now - slot.opened_at >= self._recovery_seconds:
                        slot.state = CircuitState.HALF_OPEN
                        slot.half_open_in_flight = True
                    else:
                        return False
                elif slot.state == CircuitState.HALF_OPEN:
                    if slot.half_open_in_flight:
                        return False
                    slot.half_open_in_flight = True
            return True

    def record_success(self, provider: str, model_id: str) -> None:
        with self._lock:
            for key in (f"provider:{provider}", f"model:{provider}:{model_id}"):
                slot = self._slots.get(key)
                if slot is not None:
                    slot.failures = 0
                    slot.state = CircuitState.CLOSED
                    slot.opened_at = 0.0
                    slot.half_open_in_flight = False

    def record_failure(
        self,
        provider: str,
        model_id: str,
        classification: ClassifiedFailure,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            if classification.account_wide:
                pslot = self._slot(f"provider:{provider}")
                pslot.failures = self._threshold
                pslot.state = CircuitState.OPEN
                pslot.opened_at = now
                pslot.half_open_in_flight = False
                return

            if not classification.retryable:
                return

            mslot = self._slot(f"model:{provider}:{model_id}")
            if classification.mark_model_unavailable:
                mslot.failures = self._threshold
                mslot.state = CircuitState.OPEN
                mslot.opened_at = now
                mslot.half_open_in_flight = False
                return

            mslot.failures += 1
            mslot.half_open_in_flight = False
            if mslot.failures >= self._threshold:
                mslot.state = CircuitState.OPEN
                mslot.opened_at = now

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                key: {
                    "state": slot.state.value,
                    "failures": slot.failures,
                }
                for key, slot in self._slots.items()
            }


class RoutingMetrics:
    """In-process structured counters for LLM routing observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests_by_target: dict[str, int] = {}
        self.errors_by_target: dict[str, int] = {}
        self.fallback_attempts: int = 0
        self.fallback_successes: int = 0
        self.all_providers_failed: int = 0

    def reset(self) -> None:
        with self._lock:
            self.requests_by_target.clear()
            self.errors_by_target.clear()
            self.fallback_attempts = 0
            self.fallback_successes = 0
            self.all_providers_failed = 0

    def record_attempt(self, provider: str, model_id: str, *, is_fallback: bool) -> None:
        key = f"{provider}:{model_id}"
        with self._lock:
            self.requests_by_target[key] = self.requests_by_target.get(key, 0) + 1
            if is_fallback:
                self.fallback_attempts += 1

    def record_error(self, provider: str, model_id: str) -> None:
        key = f"{provider}:{model_id}"
        with self._lock:
            self.errors_by_target[key] = self.errors_by_target.get(key, 0) + 1

    def record_success(self, *, used_fallback: bool) -> None:
        if used_fallback:
            with self._lock:
                self.fallback_successes += 1

    def record_all_failed(self) -> None:
        with self._lock:
            self.all_providers_failed += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "requests_by_target": dict(self.requests_by_target),
                "errors_by_target": dict(self.errors_by_target),
                "fallback_attempts": self.fallback_attempts,
                "fallback_successes": self.fallback_successes,
                "all_providers_failed": self.all_providers_failed,
            }


circuit_breakers = CircuitBreakerRegistry()
routing_metrics = RoutingMetrics()

