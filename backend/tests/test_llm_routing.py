from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool

from app.core.config import settings
from app.services import agent as agent_service
from app.services import llm_registry, llm_router
from app.services.llm_providers import OpenAICompatibleChatModel
from app.services.llm_resilience import (
    CircuitState,
    FailureCategory,
    circuit_breakers,
    classify_llm_error,
    routing_metrics,
)
from app.services.llm_router import AllProvidersFailedError, get_routed_chat_model


@pytest.fixture(autouse=True)
def reset_router_state(monkeypatch):
    circuit_breakers.reset()
    routing_metrics.reset()
    llm_registry.reset_discovery_cache()
    llm_router.reset_routing_decision()
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(settings, "CLOUDFLARE_API_TOKEN", None)
    monkeypatch.setattr(settings, "CLOUDFLARE_ACCOUNT_ID", None)
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)
    monkeypatch.setattr(settings, "GROQ_BILLING_ACCEPTED", False)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_FAILOVER_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER_PRIORITY", "gemini,cloudflare,groq,openrouter")
    monkeypatch.setattr(
        settings,
        "LLM_GEMINI_FALLBACK_MODELS",
        "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-3.1-flash-lite",
    )
    monkeypatch.setattr(settings, "LLM_FALLBACK_MAX_ATTEMPTS", 5)
    monkeypatch.setattr(settings, "LLM_CIRCUIT_BREAKER_THRESHOLD", 2)
    monkeypatch.setattr(settings, "LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS", 60.0)
    monkeypatch.setattr(settings, "LLM_MODEL_DISCOVERY_ENABLED", False)
    yield
    circuit_breakers.reset()
    routing_metrics.reset()
    llm_registry.reset_discovery_cache()
    llm_router.reset_routing_decision()


class FakeHTTPStatusError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class StubChatModel(BaseChatModel):
    behavior: object

    @property
    def _llm_type(self) -> str:
        return "stub"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        res = self.behavior("generate", messages)
        if isinstance(res, AIMessage):
            return ChatResult(generations=[ChatGeneration(message=res)])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=str(res)))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        yield from self.behavior("stream", messages)


def test_existing_gemini_models_preserved():
    assert set(agent_service.ALLOWED_MODELS) == {
        "gemini-3.8",
        "gemini-3.5",
        "gemini-2.5-flash",
        "gemini-3.1-flash-lite",
    }
    assert agent_service.normalize_model_name("gemini-3.1-flash-lite") == "gemini-3.1-flash-lite"
    assert agent_service.normalize_model_name("gemini-2.5-flash") == "gemini-2.5-flash"


def test_gemini_level1_failover_and_discovery_graceful_fallback(monkeypatch):
    # Enable discovery and simulate discovery API failure -> configured fallbacks remain usable
    monkeypatch.setattr(settings, "LLM_MODEL_DISCOVERY_ENABLED", True)

    class BrokenGenAIClient:
        def __init__(self, **_kwargs):
            raise RuntimeError("discovery timeout")

    import google.genai as genai_mod

    monkeypatch.setattr(genai_mod, "Client", BrokenGenAIClient)

    calls: list[tuple[str, str]] = []

    def fake_factory(entry, **_kwargs):
        def run(mode, _msgs):
            calls.append((entry.provider, entry.model_id))
            if entry.model_id == "gemini-3.1-flash-lite":
                raise FakeHTTPStatusError(429, "ResourceExhausted: 429 rate limit")
            return AIMessage(content=f"Served by {entry.model_id}")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)

    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    out = routed.invoke([HumanMessage(content="Hello")])

    assert out.content == "Served by gemini-2.5-flash"
    assert calls == [
        ("gemini", "gemini-3.1-flash-lite"),
        ("gemini", "gemini-2.5-flash"),
    ]
    decision = llm_router.get_last_routing_decision()
    assert decision is not None
    assert decision.requested_model == "gemini-3.1-flash-lite"
    assert decision.actual_provider == "gemini"
    assert decision.actual_model == "gemini-2.5-flash"
    assert decision.fallback_used is True


def test_deprecated_and_tool_incompatible_models_excluded(monkeypatch):
    monkeypatch.setattr(
        llm_registry,
        "KNOWN_MODELS",
        {
            **llm_registry.KNOWN_MODELS,
            ("gemini", "gemini-deprecated"): llm_registry.ModelEntry(
                provider="gemini",
                model_id="gemini-deprecated",
                deprecated=True,
                supports_tools=True,
            ),
            ("gemini", "gemini-no-tools"): llm_registry.ModelEntry(
                provider="gemini",
                model_id="gemini-no-tools",
                deprecated=False,
                supports_tools=False,
            ),
        },
    )
    monkeypatch.setattr(
        settings,
        "LLM_GEMINI_FALLBACK_MODELS",
        "gemini-deprecated,gemini-no-tools,gemini-2.5-flash",
    )

    chain = llm_registry.build_candidate_chain("gemini-3.1-flash-lite", require_tools=True)
    model_ids = [(c.provider, c.model_id) for c in chain]
    assert ("gemini", "gemini-deprecated") not in model_ids
    assert ("gemini", "gemini-no-tools") not in model_ids
    assert ("gemini", "gemini-2.5-flash") in model_ids


def test_cross_provider_fallback_and_account_wide_skip(monkeypatch):
    monkeypatch.setattr(settings, "CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.setattr(settings, "CLOUDFLARE_ACCOUNT_ID", "cf-acct")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(settings, "GROQ_BILLING_ACCEPTED", False)  # must be skipped!
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-key")

    calls: list[tuple[str, str]] = []

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            calls.append((entry.provider, entry.model_id))
            if entry.provider == "gemini":
                # Account-wide invalid API key -> skip remaining Gemini models immediately
                raise FakeHTTPStatusError(401, "Invalid API key")
            if entry.provider == "cloudflare":
                raise FakeHTTPStatusError(503, "Service unavailable")
            return AIMessage(content=f"Recovered via {entry.provider}:{entry.model_id}")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)

    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    out = routed.invoke([HumanMessage(content="Help")])

    assert out.content == "Recovered via openrouter:openrouter/free"
    # Note: only ONE gemini attempt (account-wide 401 skipped gemini-2.5-flash & 2.5-flash-lite),
    # Groq skipped because GROQ_BILLING_ACCEPTED is False!
    assert calls == [
        ("gemini", "gemini-3.1-flash-lite"),
        ("cloudflare", "@cf/zai-org/glm-4.7-flash"),
        ("openrouter", "openrouter/free"),
    ]


def test_non_retryable_safety_and_context_errors_do_not_failover(monkeypatch):
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-key")
    calls: list[str] = []

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            calls.append(entry.provider)
            raise FakeHTTPStatusError(400, "Blocked by safety content filter")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    with pytest.raises(FakeHTTPStatusError, match="safety"):
        routed.invoke([HumanMessage(content="Test")])
    assert calls == ["gemini"]


def test_circuit_breaker_opens_for_failing_model_only(monkeypatch):
    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            if entry.model_id == "gemini-3.1-flash-lite":
                raise FakeHTTPStatusError(429, "429 rate limit")
            return AIMessage(content="ok")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    routed = get_routed_chat_model("gemini-3.1-flash-lite")

    # Threshold is 2 -> after 2 failures, gemini-3.1-flash-lite circuit opens
    assert routed.invoke([HumanMessage(content="1")]).content == "ok"
    assert routed.invoke([HumanMessage(content="2")]).content == "ok"

    snap = circuit_breakers.snapshot()
    assert snap["model:gemini:gemini-3.1-flash-lite"]["state"] == CircuitState.OPEN.value
    assert circuit_breakers.allow_request("gemini", "gemini-2.5-flash") is True


def test_sse_streaming_fallback_before_first_token_and_no_fallback_after_token(monkeypatch):
    monkeypatch.setattr(settings, "CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.setattr(settings, "CLOUDFLARE_ACCOUNT_ID", "cf-acct")

    # Case 1: Primary fails BEFORE first visible token -> fallback streams cleanly
    def before_token_factory(entry, **_kwargs):
        def run(mode, _msgs):
            if entry.provider == "gemini":
                raise FakeHTTPStatusError(503, "overloaded before first token")
            yield ChatGenerationChunk(message=AIMessageChunk(content="Fallback "))
            yield ChatGenerationChunk(message=AIMessageChunk(content="streamed!"))

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", before_token_factory)
    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    chunks = list(routed.stream([HumanMessage(content="Hi")]))
    assert "".join(c.content for c in chunks) == "Fallback streamed!"

    # Case 2: Primary fails AFTER first visible token -> must NOT fall back or concatenate
    circuit_breakers.reset()
    fallback_called = {"value": False}

    def after_token_factory(entry, **_kwargs):
        def run(mode, _msgs):
            if entry.provider == "gemini" and entry.model_id == "gemini-3.1-flash-lite":
                yield ChatGenerationChunk(message=AIMessageChunk(content="Partial "))
                raise FakeHTTPStatusError(503, "mid-stream drop")
            fallback_called["value"] = True
            yield ChatGenerationChunk(message=AIMessageChunk(content="Should not run"))

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", after_token_factory)
    emitted: list[str] = []
    with pytest.raises(FakeHTTPStatusError, match="mid-stream drop"):
        for chunk in routed.stream([HumanMessage(content="Hi")]):
            emitted.append(chunk.content)
    assert emitted == ["Partial "]
    assert fallback_called["value"] is False


def test_openai_compatible_adapter_tool_calling(monkeypatch):
    @tool
    def lookup_ticket(ticket_id: str) -> str:
        """Look up a project ticket."""
        return f"Ticket {ticket_id}"

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "model": "@cf/zai-org/glm-4.7-flash",
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_abc",
                                    "type": "function",
                                    "function": {
                                        "name": "lookup_ticket",
                                        "arguments": json.dumps({"ticket_id": "PT-42"}),
                                    },
                                }
                            ],
                        }
                    }
                ],
            }

    import httpx

    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda self, url, headers=None, json=None: FakeResponse(),
    )

    model = OpenAICompatibleChatModel(
        provider_name="cloudflare",
        model_name="@cf/zai-org/glm-4.7-flash",
        endpoint_url="https://api.cloudflare.com/client/v4/accounts/acct/ai/v1/chat/completions",
        api_key="cf-secret",
    ).bind_tools([lookup_ticket])

    result = model.invoke([HumanMessage(content="Check PT-42")])
    assert isinstance(result, AIMessage)
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0]["name"] == "lookup_ticket"
    assert result.tool_calls[0]["args"] == {"ticket_id": "PT-42"}


def test_selected_gemini_model_succeeds_without_fallback(monkeypatch):
    calls: list[str] = []

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            calls.append(entry.model_id)
            return AIMessage(content="primary ok")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    routed = get_routed_chat_model("gemini-2.5-flash")
    out = routed.invoke([HumanMessage(content="Hello")])
    assert out.content == "primary ok"
    assert calls == ["gemini-2.5-flash"]
    decision = llm_router.get_last_routing_decision()
    assert decision is not None
    assert decision.requested_model == "gemini-2.5-flash"
    assert decision.fallback_used is False


def test_missing_optional_credentials_are_skipped():
    chain = llm_registry.build_candidate_chain("gemini-2.5-flash", require_tools=True)
    assert len(chain) >= 1
    assert chain[0].model_id == "gemini-2.5-flash"
    assert {entry.provider for entry in chain} == {"gemini"}


def test_invalid_credentials_and_timeouts_are_classified():
    auth = classify_llm_error(FakeHTTPStatusError(401, "invalid api key sk-secret"))
    assert auth.category == FailureCategory.AUTH_ERROR
    assert auth.account_wide is True
    assert "sk-secret" not in auth.safe_message

    timeout = classify_llm_error(TimeoutError("deadline exceeded while calling provider"))
    assert timeout.category == FailureCategory.TIMEOUT
    assert timeout.retryable is True


def test_embeddings_are_not_part_of_chat_failover():
    from app.services import rag

    assert rag.EMBEDDING_DIM == 3072
    source = rag._get_embeddings.__wrapped__.__code__.co_consts
    assert "gemini-embedding-001" in source
    assert "cloudflare" not in rag._get_embeddings.__wrapped__.__code__.co_names


def test_routed_model_preserves_github_tool_calls_without_executing_them(monkeypatch):
    from app.services.tools import tools as agent_tools

    github_tools = [
        tool
        for tool in agent_tools
        if tool.name.startswith("github_")
    ]
    assert {tool.name for tool in github_tools} == {
        "github_repository_metadata",
        "github_read_file",
        "github_pull_requests",
        "github_recent_commits",
        "github_workflow_runs",
        "github_open_issues",
    }
    executed: list[str] = []
    for tool in github_tools:
        monkeypatch.setattr(tool, "func", lambda *args, _name=tool.name, **kwargs: executed.append(_name))

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "github_read_file",
                        "args": {"path": "README.md"},
                        "id": "call_readme",
                        "type": "tool_call",
                    }
                ],
            )

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    routed = get_routed_chat_model("gemini-2.5-flash").bind_tools(github_tools)
    result = routed.invoke([HumanMessage(content="Summarize the README.")])
    assert result.tool_calls[0]["id"] == "call_readme"
    assert result.tool_calls[0]["name"] == "github_read_file"
    assert result.tool_calls[0]["args"] == {"path": "README.md"}
    assert executed == []


def test_all_providers_failed_raises_explicit_error(monkeypatch):
    def always_fail(entry, **_kwargs):
        def run(_mode, _msgs):
            raise FakeHTTPStatusError(503, "all down")

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", always_fail)
    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    with pytest.raises(AllProvidersFailedError):
        routed.invoke([HumanMessage(content="Hi")])
    assert routing_metrics.snapshot()["all_providers_failed"] == 1


def test_default_model_preference_policy_and_display_names():
    assert llm_registry.DEFAULT_MODEL_PREFERENCE == (
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash",
    )
    assert llm_registry.resolve_policy_model() == "gemini-3.1-flash-lite"
    order = llm_registry.get_preferred_model_order()
    assert order[:2] == ("gemini-3.1-flash-lite", "gemini-2.5-flash")
    assert llm_registry.get_model_display_name("gemini-3.1-flash-lite") == "Gemini Flash-Lite"
    assert llm_registry.get_model_display_name("gemini-2.5-flash") == "Gemini Flash"


def test_streaming_emits_live_fallback_events_before_next_model_tokens_and_tracks_metadata(monkeypatch):
    import queue
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk
    from app.services.status_channel import attach_status_queue, detach_status_queue

    timeline: list[tuple[str, Any]] = []
    status_q: queue.SimpleQueue[tuple[str, dict[str, Any]]] = queue.SimpleQueue()

    def drain_events():
        while not status_q.empty():
            ev_name, ev_payload = status_q.get_nowait()
            timeline.append((ev_name, ev_payload))

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            if entry.model_id == "gemini-3.1-flash-lite":
                raise FakeHTTPStatusError(429, "rate limited")
            return [
                ChatGenerationChunk(message=AIMessageChunk(content="hello ")),
                ChatGenerationChunk(message=AIMessageChunk(content="from flash")),
            ]

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    token = attach_status_queue(status_q)
    try:
        routed = get_routed_chat_model(llm_registry.resolve_policy_model())
        for chunk in routed.stream([HumanMessage(content="Explain architecture")]):
            drain_events()
            if chunk.content:
                timeline.append(("token", chunk.content))
        drain_events()
    finally:
        detach_status_queue(token)

    event_names = [item[0] for item in timeline]
    assert event_names == [
        "model_attempt",
        "model_fallback",
        "model_attempt",
        "model_selected",
        "token",
        "token",
    ]
    assert timeline[1][1]["previous_model"] == "gemini-3.1-flash-lite"
    assert timeline[1][1]["next_model"] == "gemini-2.5-flash"
    assert timeline[1][1]["reason"] == "rate_limit"
    assert timeline[3][1]["actual_model"] == "gemini-2.5-flash"
    assert timeline[3][1]["fallback_used"] is True

    decision = llm_router.get_last_routing_decision()
    assert decision is not None
    assert decision.policy_name == llm_registry.DEFAULT_MODEL_POLICY_NAME
    assert decision.preferred_model == "gemini-3.1-flash-lite"
    assert decision.attempted_models == ("gemini-3.1-flash-lite", "gemini-2.5-flash")
    assert decision.actual_model == "gemini-2.5-flash"
    assert decision.fallback_used is True
    assert decision.attempt_count == 2
    assert decision.failure_category == "rate_limit"
    assert decision.routing_duration_ms >= 0


def test_prose_error_text_does_not_trigger_failover(monkeypatch):
    calls: list[str] = []

    def fake_factory(entry, **_kwargs):
        def run(_mode, _msgs):
            calls.append(entry.model_id)
            return "I encountered an error in your SQL query: missing FROM clause."

        return StubChatModel(behavior=run)

    monkeypatch.setattr(llm_router, "create_provider_chat_model", fake_factory)
    routed = get_routed_chat_model("gemini-3.1-flash-lite")
    out = routed.invoke([HumanMessage(content="Debug my SQL")])
    assert "encountered an error" in out.content
    assert calls == ["gemini-3.1-flash-lite"]
    decision = llm_router.get_last_routing_decision()
    assert decision is not None
    assert decision.fallback_used is False

