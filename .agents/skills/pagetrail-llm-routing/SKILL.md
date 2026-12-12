---
name: pagetrail-llm-routing
description: Safely maintain and extend Pagetrail's central model preference policy, RoutedChatModel failover, and real-time SSE status/routing events.
---

# Pagetrail LLM Routing & Live Status Skill

Use this skill when modifying model selection, failover behavior, or live agent status events in Pagetrail.

## Key Files

- `backend/app/services/llm_registry.py`: `KNOWN_MODELS`, `DEFAULT_MODEL_PREFERENCE`, `resolve_policy_model()`, `build_candidate_chain()`, `get_model_display_name()`.
- `backend/app/services/llm_router.py`: `RoutedChatModel`, `RoutingDecision`, `get_last_routing_decision()`.
- `backend/app/services/llm_resilience.py`: `classify_llm_error()`, `FailureCategory`, `circuit_breakers`.
- `backend/app/services/status_channel.py`: `attach_status_queue()`, `detach_status_queue()`, `emit_status_event()`.
- `backend/app/api/routes/chat.py`: `/api/chat` and `/api/chat/stream` SSE event generator.
- `frontend/src/components/LatticeLoader.tsx` & `frontend/src/App.tsx`: SSE frame handling and live thinking/model status display.

## Invariants

1. **Do not invent or remove model IDs**: All candidates must come from `KNOWN_MODELS` and respect `deprecated`, `enabled_fallback`, `supports_tools`, and `supports_streaming`.
2. **Backend owns model selection**: `chat.py` resolves `resolve_policy_model()` rather than trusting `request.model`.
3. **Stream safety**: Never fail over after `emitted_any` is `True`. Never inspect assistant prose for `"error"` to trigger failover; use `classify_llm_error(exc)` on provider exceptions only.
4. **Real-time event order**: Emit `model_attempt` -> (on retryable pre-token failure) `model_fallback` -> `model_attempt` -> `model_selected` via `emit_status_event()` before yielding `delta` tokens.
5. **Cleanup**: Always detach the request-scoped status queue and join/cancel the stream worker in `finally`.

