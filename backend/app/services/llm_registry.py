from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from app.core.config import settings
from app.services.model_config import DEFAULT_MODEL

logger = logging.getLogger(__name__)

# Preserved frontend/user-selectable Gemini models (never removed or renamed).
USER_SELECTABLE_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.8",
    "gemini-3.5",
    "gemini-2.5-flash",
    "gemini-3.1-flash-lite",
)

DEFAULT_MODEL_POLICY_NAME = "pagetrail_default_v1"
DEFAULT_MODEL_PREFERENCE: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
)

MODEL_DISPLAY_NAMES: dict[str, str] = {
    "gemini-3.1-flash-lite": "Gemini Flash-Lite",
    "gemini-2.5-flash": "Gemini Flash",
    "gemini-2.5-flash-lite": "Gemini 2.5 Flash-Lite",
    "gemini-3.8": "Gemini 3.8",
    "gemini-3.5": "Gemini 3.5",
    "@cf/zai-org/glm-4.7-flash": "GLM-4.7 Flash",
    "openai/gpt-oss-120b": "GPT-OSS 120B",
    "openrouter/free": "OpenRouter Free",
}


def get_model_display_name(model_id: str) -> str:
    return MODEL_DISPLAY_NAMES.get(model_id, model_id)


def get_preferred_model_order() -> tuple[str, ...]:
    """Return the central application-owned Gemini model preference order."""
    configured = [
        item.strip()
        for item in getattr(settings, "LLM_DEFAULT_MODEL_PREFERENCE", "").split(",")
        if item.strip()
    ]
    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in [*configured, *DEFAULT_MODEL_PREFERENCE, *USER_SELECTABLE_GEMINI_MODELS]:
        if candidate in seen:
            continue
        known = KNOWN_MODELS.get(("gemini", candidate))
        if known is not None and not known.deprecated:
            seen.add(candidate)
            ordered.append(candidate)
    return tuple(ordered)


def resolve_policy_model() -> str:
    """Return the primary model selected by Pagetrail's application policy."""
    for candidate in get_preferred_model_order():
        known = KNOWN_MODELS.get(("gemini", candidate))
        if known is not None and (known.enabled_fallback or candidate in DEFAULT_MODEL_PREFERENCE):
            return candidate
    return DEFAULT_MODEL


@dataclass(frozen=True)
class ModelEntry:
    provider: str
    model_id: str
    supports_tools: bool = True
    supports_streaming: bool = True
    context_window: int = 128_000
    max_output_tokens: int = 8_192
    deprecated: bool = False
    enabled_fallback: bool = True
    user_selectable: bool = False


# Known-good registry distinguishing capabilities, deprecation, and fallback eligibility.
KNOWN_MODELS: dict[tuple[str, str], ModelEntry] = {
    ("gemini", "gemini-3.1-flash-lite"): ModelEntry(
        provider="gemini",
        model_id="gemini-3.1-flash-lite",
        supports_tools=True,
        supports_streaming=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
        user_selectable=True,
    ),
    ("gemini", "gemini-2.5-flash"): ModelEntry(
        provider="gemini",
        model_id="gemini-2.5-flash",
        supports_tools=True,
        supports_streaming=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
        user_selectable=True,
    ),
    ("gemini", "gemini-2.5-flash-lite"): ModelEntry(
        provider="gemini",
        model_id="gemini-2.5-flash-lite",
        supports_tools=True,
        supports_streaming=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
        user_selectable=False,
    ),
    ("gemini", "gemini-3.8"): ModelEntry(
        provider="gemini",
        model_id="gemini-3.8",
        supports_tools=True,
        supports_streaming=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
        enabled_fallback=False,
        user_selectable=True,
    ),
    ("gemini", "gemini-3.5"): ModelEntry(
        provider="gemini",
        model_id="gemini-3.5",
        supports_tools=True,
        supports_streaming=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
        enabled_fallback=False,
        user_selectable=True,
    ),
    ("cloudflare", "@cf/zai-org/glm-4.7-flash"): ModelEntry(
        provider="cloudflare",
        model_id="@cf/zai-org/glm-4.7-flash",
        supports_tools=True,
        supports_streaming=True,
        context_window=131_072,
        max_output_tokens=16_384,
    ),
    ("groq", "openai/gpt-oss-120b"): ModelEntry(
        provider="groq",
        model_id="openai/gpt-oss-120b",
        supports_tools=True,
        supports_streaming=True,
        context_window=131_072,
        max_output_tokens=65_536,
    ),
    ("openrouter", "openrouter/free"): ModelEntry(
        provider="openrouter",
        model_id="openrouter/free",
        supports_tools=True,
        supports_streaming=True,
        context_window=128_000,
        max_output_tokens=8_192,
    ),
}

_discovery_lock = threading.Lock()
_discovered_gemini_models: set[str] | None = None
_discovery_fetched_at: float = 0.0


def reset_discovery_cache() -> None:
    global _discovered_gemini_models, _discovery_fetched_at
    with _discovery_lock:
        _discovered_gemini_models = None
        _discovery_fetched_at = 0.0


def discover_gemini_models() -> set[str] | None:
    """Optionally discover Gemini Developer API models with a TTL cache.

    Returns None when discovery is disabled or unavailable so callers fall back
    gracefully to the configured known-good Gemini registry.
    """
    global _discovered_gemini_models, _discovery_fetched_at

    if not settings.LLM_MODEL_DISCOVERY_ENABLED or not settings.GEMINI_API_KEY:
        return None

    now = time.monotonic()
    with _discovery_lock:
        if (
            _discovered_gemini_models is not None
            and now - _discovery_fetched_at < max(10.0, settings.LLM_MODEL_DISCOVERY_TTL_SECONDS)
        ):
            return set(_discovered_gemini_models)

    try:
        from google import genai

        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        discovered: set[str] = set()
        for model_obj in client.models.list():
            raw_name = getattr(model_obj, "name", "") or ""
            model_id = raw_name.removeprefix("models/")
            if not model_id:
                continue
            actions = getattr(model_obj, "supported_actions", None) or []
            if actions and "generateContent" not in actions:
                continue
            # Never auto-enable unknown models that have not been verified for tools/streaming.
            known = KNOWN_MODELS.get(("gemini", model_id))
            if known is not None and not known.deprecated and known.supports_tools:
                discovered.add(model_id)

        with _discovery_lock:
            _discovered_gemini_models = discovered
            _discovery_fetched_at = time.monotonic()
        return set(discovered)
    except Exception:
        logger.warning("Gemini model discovery failed; retaining configured fallback registry", exc_info=True)
        with _discovery_lock:
            if _discovered_gemini_models is not None:
                return set(_discovered_gemini_models)
        return None


def _is_provider_configured(provider: str) -> bool:
    if provider == "gemini":
        return bool(settings.GEMINI_API_KEY)
    if provider == "cloudflare":
        return bool(settings.CLOUDFLARE_API_TOKEN and settings.CLOUDFLARE_ACCOUNT_ID)
    if provider == "groq":
        return bool(settings.GROQ_API_KEY and settings.GROQ_BILLING_ACCEPTED)
    if provider == "openrouter":
        return bool(settings.OPENROUTER_API_KEY)
    return False


def _is_compatible(entry: ModelEntry, *, require_tools: bool, require_streaming: bool) -> bool:
    if entry.deprecated:
        return False
    if require_tools and not entry.supports_tools:
        return False
    if require_streaming and not entry.supports_streaming:
        return False
    return True


def _resolve_entry(provider: str, model_id: str, *, is_primary: bool = False) -> ModelEntry:
    known = KNOWN_MODELS.get((provider, model_id))
    if known is not None:
        return known
    return ModelEntry(
        provider=provider,
        model_id=model_id,
        supports_tools=is_primary,
        supports_streaming=True,
        enabled_fallback=False,
        user_selectable=is_primary,
    )


def build_candidate_chain(
    requested_model: str,
    *,
    require_tools: bool = True,
    require_streaming: bool = False,
) -> list[ModelEntry]:
    """Build ordered, compatible provider/model candidates for a single invocation.

    The user's selected Gemini model is always attempted first (when Gemini is
    configured). Compatible Gemini fallback models come next, followed by
    configured external providers according to `LLM_PROVIDER_PRIORITY`.
    """
    normalized_requested = (requested_model or DEFAULT_MODEL).strip()
    if normalized_requested not in USER_SELECTABLE_GEMINI_MODELS:
        normalized_requested = DEFAULT_MODEL

    candidates: list[ModelEntry] = []
    seen: set[tuple[str, str]] = set()

    def _add(entry: ModelEntry, *, allow_primary: bool = False) -> None:
        key = (entry.provider, entry.model_id)
        if key in seen:
            return
        if not _is_provider_configured(entry.provider):
            return
        if not allow_primary and not entry.enabled_fallback:
            return
        if not _is_compatible(entry, require_tools=require_tools, require_streaming=require_streaming):
            return
        seen.add(key)
        candidates.append(entry)

    # 1. User-selected Gemini model is always first.
    primary_entry = _resolve_entry("gemini", normalized_requested, is_primary=True)
    _add(primary_entry, allow_primary=True)

    if not settings.LLM_FAILOVER_ENABLED:
        return candidates

    discovered_gemini = discover_gemini_models()
    provider_priority = [
        p.strip().lower()
        for p in settings.LLM_PROVIDER_PRIORITY.split(",")
        if p.strip()
    ]

    for provider in provider_priority:
        if not _is_provider_configured(provider):
            continue
        if provider == "gemini":
            configured_fallbacks = [
                m.strip()
                for m in settings.LLM_GEMINI_FALLBACK_MODELS.split(",")
                if m.strip()
            ]
            fallback_ids = list(dict.fromkeys([*get_preferred_model_order(), *configured_fallbacks]))
            for model_id in fallback_ids:
                if discovered_gemini is not None and model_id not in discovered_gemini:
                    continue
                entry = _resolve_entry("gemini", model_id)
                _add(entry)
        elif provider == "cloudflare":
            entry = _resolve_entry("cloudflare", settings.LLM_CLOUDFLARE_MODEL.strip())
            _add(entry)
        elif provider == "groq":
            entry = _resolve_entry("groq", settings.LLM_GROQ_MODEL.strip())
            _add(entry)
        elif provider == "openrouter":
            entry = _resolve_entry("openrouter", settings.LLM_OPENROUTER_MODEL.strip())
            _add(entry)

    max_attempts = max(1, settings.LLM_FALLBACK_MAX_ATTEMPTS)
    return candidates[:max_attempts]

