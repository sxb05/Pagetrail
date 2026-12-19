from __future__ import annotations

import logging
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.core.config import settings
from app.services.latency_metrics import get_latency_tracker
from app.services.llm_providers import create_provider_chat_model, get_gemini_afc_disable_config
from app.services.llm_registry import (
    DEFAULT_MODEL_POLICY_NAME,
    ModelEntry,
    build_candidate_chain,
    get_model_display_name,
)
from app.services.llm_resilience import (
    ClassifiedFailure,
    circuit_breakers,
    classify_llm_error,
    routing_metrics,
)
from app.services.status_channel import emit_status_event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutingDecision:
    request_id: str
    requested_model: str
    actual_provider: str
    actual_model: str
    fallback_used: bool
    attempts: int
    total_duration_ms: float
    policy_name: str = DEFAULT_MODEL_POLICY_NAME
    preferred_model: str = ""
    attempted_models: tuple[str, ...] = ()
    failure_category: str | None = None

    @property
    def attempt_count(self) -> int:
        return self.attempts

    @property
    def routing_duration_ms(self) -> float:
        return self.total_duration_ms


_LAST_ROUTING_DECISION: ContextVar[RoutingDecision | None] = ContextVar(
    "pagetrail_last_routing_decision",
    default=None,
)


def reset_routing_decision() -> None:
    _LAST_ROUTING_DECISION.set(None)


def get_last_routing_decision() -> RoutingDecision | None:
    return _LAST_ROUTING_DECISION.get()


def _sync_circuit_config() -> None:
    circuit_breakers.configure(
        threshold=settings.LLM_CIRCUIT_BREAKER_THRESHOLD,
        recovery_seconds=settings.LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS,
    )


def _chunk_has_visible_or_tool_output(chunk: ChatGenerationChunk) -> bool:
    msg = chunk.message
    if getattr(msg, "tool_call_chunks", None) or getattr(msg, "tool_calls", None):
        return True
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        return bool(content)
    if isinstance(content, list):
        return any(
            (isinstance(part, str) and bool(part))
            or (isinstance(part, dict) and part.get("type") == "text" and bool(part.get("text")))
            for part in content
        )
    return False


class AllProvidersFailedError(RuntimeError):
    """Raised when all eligible LLM providers/models fail."""


class RoutedChatModel(BaseChatModel):
    """Centralized LangChain-compatible router with two-level failover and SSE safety."""

    requested_model: str
    temperature: float = 0.2
    timeout_seconds: float | None = None
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "pagetrail_routed_chat_model"

    def bind_tools(
        self,
        tools: Sequence[Any],
        **kwargs: Any,
    ) -> "RoutedChatModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _prepare_target(self, entry: ModelEntry) -> BaseChatModel:
        model = create_provider_chat_model(
            entry,
            temperature=self.temperature,
            timeout_seconds=self.timeout_seconds,
        )
        if self.bound_tools:
            model = model.bind_tools(self.bound_tools)
        if entry.provider == "gemini" and type(model).__name__ == "ChatGoogleGenerativeAI":
            afc_config = get_gemini_afc_disable_config()
            if afc_config is not None:
                model = model.bind(automatic_function_calling=afc_config)
        return model

    def _eligible_candidates(self, *, require_streaming: bool) -> list[ModelEntry]:
        _sync_circuit_config()
        return build_candidate_chain(
            self.requested_model,
            require_tools=bool(self.bound_tools),
            require_streaming=require_streaming,
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        request_id = uuid.uuid4().hex[:12]
        start_total = time.monotonic()
        candidates = self._eligible_candidates(require_streaming=False)
        if not candidates:
            routing_metrics.record_all_failed()
            raise AllProvidersFailedError("No eligible LLM provider is configured.")

        skipped_providers: set[str] = set()
        last_exc: Exception | None = None
        last_failed_entry: ModelEntry | None = None
        last_failure: ClassifiedFailure | None = None
        attempted_models: list[str] = []
        attempt_num = 0

        for idx, entry in enumerate(candidates):
            if entry.provider in skipped_providers:
                continue
            if not circuit_breakers.allow_request(entry.provider, entry.model_id):
                logger.info(
                    "llm_route_skipped request_id=%s provider=%s model=%s reason=circuit_open",
                    request_id,
                    entry.provider,
                    entry.model_id,
                )
                continue

            attempt_num += 1
            attempted_models.append(entry.model_id)
            is_fallback = idx > 0 or entry.model_id != self.requested_model
            if last_failed_entry is not None and last_failure is not None:
                prev_name = get_model_display_name(last_failed_entry.model_id)
                next_name = get_model_display_name(entry.model_id)
                emit_status_event(
                    "model_fallback",
                    {
                        "previous_model": last_failed_entry.model_id,
                        "previous_display_name": prev_name,
                        "next_model": entry.model_id,
                        "next_display_name": next_name,
                        "reason": last_failure.category.value,
                        "message": f"{prev_name} is temporarily unavailable. Switching to {next_name}.",
                    },
                )
            emit_status_event(
                "model_attempt",
                {
                    "model": entry.model_id,
                    "display_name": get_model_display_name(entry.model_id),
                    "provider": entry.provider,
                    "attempt": attempt_num,
                },
            )
            routing_metrics.record_attempt(entry.provider, entry.model_id, is_fallback=is_fallback)
            attempt_start = time.monotonic()
            try:
                target = self._prepare_target(entry)
                result = target._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
                duration_ms = (time.monotonic() - attempt_start) * 1000.0
                total_ms = (time.monotonic() - start_total) * 1000.0
                circuit_breakers.record_success(entry.provider, entry.model_id)
                routing_metrics.record_success(used_fallback=is_fallback)
                emit_status_event(
                    "model_selected",
                    {
                        "actual_model": entry.model_id,
                        "display_name": get_model_display_name(entry.model_id),
                        "provider": entry.provider,
                        "fallback_used": is_fallback,
                    },
                )

                decision = RoutingDecision(
                    request_id=request_id,
                    requested_model=self.requested_model,
                    preferred_model=candidates[0].model_id if candidates else self.requested_model,
                    attempted_models=tuple(attempted_models),
                    actual_provider=entry.provider,
                    actual_model=entry.model_id,
                    fallback_used=is_fallback,
                    attempts=attempt_num,
                    failure_category=last_failure.category.value if last_failure else None,
                    total_duration_ms=round(total_ms, 2),
                )
                _LAST_ROUTING_DECISION.set(decision)
                tracker = get_latency_tracker()
                if tracker is not None:
                    tracker.provider = entry.provider
                    tracker.selected_model = entry.model_id
                    tracker.model_attempt_count += len(attempts)
                    if is_fallback:
                        tracker.fallback_duration_ms += max(0.0, total_ms - duration_ms)
                    tracker.record_stage("llm_call", duration_ms)
                logger.info(
                    "llm_route_success request_id=%s requested_model=%s actual_provider=%s actual_model=%s attempt=%d fallback=%s streaming=false duration_ms=%.1f total_ms=%.1f",
                    request_id,
                    self.requested_model,
                    entry.provider,
                    entry.model_id,
                    attempt_num,
                    is_fallback,
                    duration_ms,
                    total_ms,
                )
                # Annotate response_metadata without changing user's saved model preference.
                if result.generations:
                    msg = result.generations[0].message
                    if isinstance(msg, AIMessage):
                        msg.response_metadata = {
                            **(msg.response_metadata or {}),
                            "requested_model": self.requested_model,
                            "actual_provider": entry.provider,
                            "actual_model": entry.model_id,
                            "fallback_used": is_fallback,
                        }
                return result
            except Exception as exc:
                duration_ms = (time.monotonic() - attempt_start) * 1000.0
                classification = classify_llm_error(exc)
                last_exc = exc
                last_failed_entry = entry
                last_failure = classification
                routing_metrics.record_error(entry.provider, entry.model_id)
                circuit_breakers.record_failure(entry.provider, entry.model_id, classification)
                if classification.account_wide:
                    skipped_providers.add(entry.provider)

                logger.warning(
                    "llm_route_failure request_id=%s requested_model=%s provider=%s model=%s attempt=%d category=%s retryable=%s account_wide=%s streaming=false duration_ms=%.1f",
                    request_id,
                    self.requested_model,
                    entry.provider,
                    entry.model_id,
                    attempt_num,
                    classification.category.value,
                    classification.retryable,
                    classification.account_wide,
                    duration_ms,
                )
                if not classification.retryable:
                    raise

        routing_metrics.record_all_failed()
        if last_exc is not None:
            raise AllProvidersFailedError(
                f"All configured LLM providers failed for model {self.requested_model}."
            ) from last_exc
        raise AllProvidersFailedError("All eligible LLM circuits are currently open.")

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        request_id = uuid.uuid4().hex[:12]
        start_total = time.monotonic()
        candidates = self._eligible_candidates(require_streaming=True)
        if not candidates:
            routing_metrics.record_all_failed()
            raise AllProvidersFailedError("No eligible streaming LLM provider is configured.")

        skipped_providers: set[str] = set()
        last_exc: Exception | None = None
        last_failed_entry: ModelEntry | None = None
        last_failure: ClassifiedFailure | None = None
        attempted_models: list[str] = []
        attempt_num = 0

        for idx, entry in enumerate(candidates):
            if entry.provider in skipped_providers:
                continue
            if not circuit_breakers.allow_request(entry.provider, entry.model_id):
                continue

            attempt_num += 1
            attempted_models.append(entry.model_id)
            is_fallback = idx > 0 or entry.model_id != self.requested_model
            if last_failed_entry is not None and last_failure is not None:
                prev_name = get_model_display_name(last_failed_entry.model_id)
                next_name = get_model_display_name(entry.model_id)
                emit_status_event(
                    "model_fallback",
                    {
                        "previous_model": last_failed_entry.model_id,
                        "previous_display_name": prev_name,
                        "next_model": entry.model_id,
                        "next_display_name": next_name,
                        "reason": last_failure.category.value,
                        "message": f"{prev_name} is temporarily unavailable. Switching to {next_name}.",
                    },
                )
            emit_status_event(
                "model_attempt",
                {
                    "model": entry.model_id,
                    "display_name": get_model_display_name(entry.model_id),
                    "provider": entry.provider,
                    "attempt": attempt_num,
                },
            )
            routing_metrics.record_attempt(entry.provider, entry.model_id, is_fallback=is_fallback)
            attempt_start = time.monotonic()
            emitted_any = False

            try:
                target = self._prepare_target(entry)
                for chunk in target._stream(messages, stop=stop, run_manager=run_manager, **kwargs):
                    if _chunk_has_visible_or_tool_output(chunk):
                        if not emitted_any:
                            emit_status_event(
                                "model_selected",
                                {
                                    "actual_model": entry.model_id,
                                    "display_name": get_model_display_name(entry.model_id),
                                    "provider": entry.provider,
                                    "fallback_used": is_fallback,
                                },
                            )
                        emitted_any = True
                    yield chunk

                duration_ms = (time.monotonic() - attempt_start) * 1000.0
                total_ms = (time.monotonic() - start_total) * 1000.0
                circuit_breakers.record_success(entry.provider, entry.model_id)
                routing_metrics.record_success(used_fallback=is_fallback)
                if not emitted_any:
                    emit_status_event(
                        "model_selected",
                        {
                            "actual_model": entry.model_id,
                            "display_name": get_model_display_name(entry.model_id),
                            "provider": entry.provider,
                            "fallback_used": is_fallback,
                        },
                    )
                _LAST_ROUTING_DECISION.set(
                    RoutingDecision(
                        request_id=request_id,
                        requested_model=self.requested_model,
                        preferred_model=candidates[0].model_id if candidates else self.requested_model,
                        attempted_models=tuple(attempted_models),
                        actual_provider=entry.provider,
                        actual_model=entry.model_id,
                        fallback_used=is_fallback,
                        attempts=attempt_num,
                        failure_category=last_failure.category.value if last_failure else None,
                        total_duration_ms=round(total_ms, 2),
                    )
                )
                tracker = get_latency_tracker()
                if tracker is not None:
                    tracker.provider = entry.provider
                    tracker.selected_model = entry.model_id
                    tracker.model_attempt_count += len(attempts)
                    if is_fallback:
                        tracker.fallback_duration_ms += max(0.0, total_ms - duration_ms)
                    tracker.record_stage("llm_stream_call", duration_ms)
                logger.info(
                    "llm_route_success request_id=%s requested_model=%s actual_provider=%s actual_model=%s attempt=%d fallback=%s streaming=true duration_ms=%.1f total_ms=%.1f",
                    request_id,
                    self.requested_model,
                    entry.provider,
                    entry.model_id,
                    attempt_num,
                    is_fallback,
                    duration_ms,
                    total_ms,
                )
                return
            except Exception as exc:
                duration_ms = (time.monotonic() - attempt_start) * 1000.0
                classification = classify_llm_error(exc)
                last_exc = exc
                last_failed_entry = entry
                last_failure = classification
                routing_metrics.record_error(entry.provider, entry.model_id)
                circuit_breakers.record_failure(entry.provider, entry.model_id, classification)
                if classification.account_wide:
                    skipped_providers.add(entry.provider)

                logger.warning(
                    "llm_route_failure request_id=%s requested_model=%s provider=%s model=%s attempt=%d category=%s retryable=%s account_wide=%s streaming=true emitted_any=%s duration_ms=%.1f",
                    request_id,
                    self.requested_model,
                    entry.provider,
                    entry.model_id,
                    attempt_num,
                    classification.category.value,
                    classification.retryable,
                    classification.account_wide,
                    emitted_any,
                    duration_ms,
                )
                # Critical SSE safety rule: never fall back or restart after visible
                # tokens or tool calls have already been emitted.
                if emitted_any or not classification.retryable:
                    raise

        routing_metrics.record_all_failed()
        if last_exc is not None:
            raise AllProvidersFailedError(
                f"All configured streaming LLM providers failed for model {self.requested_model}."
            ) from last_exc
        raise AllProvidersFailedError("All eligible streaming LLM circuits are currently open.")


def get_routed_chat_model(
    requested_model: str,
    *,
    temperature: float = 0.2,
    timeout_seconds: float | None = None,
) -> RoutedChatModel:
    return RoutedChatModel(
        requested_model=requested_model,
        temperature=temperature,
        timeout_seconds=timeout_seconds,
    )

