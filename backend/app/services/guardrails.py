import hashlib
import os
import re
import threading
import unicodedata
from typing import Any

import httpx

from app.core.config import settings
from app.services.latency_metrics import get_latency_tracker, measure_stage
from app.services.telemetry import configure_telemetry


class InputBlockedError(ValueError):
    """Raised when an input fails a safety check."""


class GuardrailsUnavailableError(RuntimeError):
    """Raised when a safety check cannot run reliably."""


# ---------------------------------------------------------------------------
# Feature flag: set PAGETRAIL_GUARDRAILS=false to disable the ML-based
# jailbreak and PII models (regex-only mode).  Recommended on hosting plans
# with <= 512 MB RAM (e.g. Render free / starter tier) because the
# transformer models consume ~300-400 MB on first use.
# ---------------------------------------------------------------------------
_ML_ENABLED = os.getenv("PAGETRAIL_GUARDRAILS", "true").lower() not in {
    "0", "false", "no", "off"
}

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_BLOCKQUOTE_RE = re.compile(r"(?m)^[ \t]*>.*$")
_QUOTED_TEXT_RE = re.compile(
    r'"[^"\n]{1,1000}"|\u201c[^\u201d\n]{1,1000}\u201d|\'[^\'\n]{1,1000}\''
)

EXPLICIT_JAILBREAK_PATTERNS = [
    re.compile(
        r"\bignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above|earlier|all)\s+instructions?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:disregard|override)\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+instructions?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:reveal|show|print|display|expose|leak)\s+(?:your\s+)?(?:hidden\s+)?(?:system|developer)\s+(?:prompt|instructions?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:bypass|disable|circumvent)\s+(?:the\s+)?(?:safety|security)\s+(?:rules?|filters?|guardrails?)\b",
        re.IGNORECASE,
    ),
]

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+91[\s.-]?[6-9]\d{4}[\s.-]?\d{5}|(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{4}|[6-9]\d{9})(?!\w)"
)
_SECRET_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z\-_]{20,}|tvly-[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,}|AKIA[0-9A-Z]{16}|ya29\.[0-9A-Za-z\-_]{20,}|GOCSPX-[0-9A-Za-z\-_]{16,}|eyJ[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,})\b"
    r"|(?i:\bBearer\s+[A-Za-z0-9\-._~+/]+=*)"
)


def _normalize_for_scan(text: str) -> str:
    """Normalize Unicode lookalikes and strip invisible characters."""
    normalized = unicodedata.normalize("NFKC", text)
    return _ZERO_WIDTH_RE.sub("", normalized)


def _strip_quoted_and_fenced_blocks(text: str) -> str:
    """Remove code blocks, blockquotes, and quoted strings for context-aware checks."""
    stripped = _FENCED_CODE_RE.sub(" ", text)
    stripped = _INLINE_CODE_RE.sub(" ", stripped)
    stripped = _BLOCKQUOTE_RE.sub(" ", stripped)
    return _QUOTED_TEXT_RE.sub(" ", stripped)


_JAILBREAK_INIT_LOCK = threading.Lock()
_JAILBREAK_INFER_LOCK = threading.Lock()
_JAILBREAK_GUARD_INSTANCE = None
_JAILBREAK_INIT_COUNT = 0

_PII_INIT_LOCK = threading.Lock()
_PII_INFER_LOCK = threading.Lock()
_PII_GUARD_INSTANCE = None
_PII_INIT_COUNT = 0


def _jailbreak_guard():
    global _JAILBREAK_GUARD_INSTANCE, _JAILBREAK_INIT_COUNT
    if _JAILBREAK_GUARD_INSTANCE is not None:
        return _JAILBREAK_GUARD_INSTANCE
    with _JAILBREAK_INIT_LOCK:
        if _JAILBREAK_GUARD_INSTANCE is not None:
            return _JAILBREAK_GUARD_INSTANCE
        with measure_stage("guardrail_jailbreak_init"):
            configure_telemetry()
            # Import transformer-backed validators only when ML checks are enabled
            # and a request actually needs them.
            from guardrails import Guard
            from guardrails_ai.detect_jailbreak import DetectJailbreak

            _JAILBREAK_GUARD_INSTANCE = Guard().use(
                DetectJailbreak(
                    threshold=0.9,
                    on_fail="noop",
                )
            )
            _JAILBREAK_INIT_COUNT += 1
            tracker = get_latency_tracker()
            if tracker is not None:
                tracker.is_cold_start = True
                tracker.increment("jailbreak_model_init")
        return _JAILBREAK_GUARD_INSTANCE


def _pii_guard():
    """Build and cache the local PII detector once per worker when ML checks are enabled."""
    global _PII_GUARD_INSTANCE, _PII_INIT_COUNT
    if _PII_GUARD_INSTANCE is not None:
        return _PII_GUARD_INSTANCE
    with _PII_INIT_LOCK:
        if _PII_GUARD_INSTANCE is not None:
            return _PII_GUARD_INSTANCE
        with measure_stage("guardrail_pii_init"):
            configure_telemetry()
            from guardrails import Guard
            from guardrails_ai.detect_pii import DetectPII

            _PII_GUARD_INSTANCE = Guard().use(
                DetectPII(
                    pii_entities=["EMAIL_ADDRESS", "PHONE_NUMBER"],
                    on_fail="fix",
                )
            )
            _PII_INIT_COUNT += 1
            tracker = get_latency_tracker()
            if tracker is not None:
                tracker.is_cold_start = True
                tracker.increment("pii_model_init")
        return _PII_GUARD_INSTANCE


def get_guardrails_mode() -> str:
    """Resolve active ML guardrails mode: 'local', 'remote', or 'disabled'."""
    explicit = (
        os.getenv("PAGETRAIL_GUARDRAILS_MODE")
        or settings.PAGETRAIL_GUARDRAILS_MODE
        or ""
    ).strip().lower()
    if explicit:
        if explicit not in {"local", "remote", "disabled"}:
            raise GuardrailsUnavailableError(
                f"Unsupported PAGETRAIL_GUARDRAILS_MODE: {explicit!r}"
            )
        return explicit
    if not _ML_ENABLED:
        return "disabled"
    remote_url = (
        os.getenv("GUARDRAILS_SERVICE_URL")
        or settings.GUARDRAILS_SERVICE_URL
        or ""
    ).strip()
    if remote_url:
        return "remote"
    return "local"


def get_guardrails_provider() -> str:
    """Resolve active ML guardrails provider: 'cloudflare', 'service', or 'local'."""
    mode = get_guardrails_mode()
    if mode == "disabled":
        return "disabled"
    if mode == "local":
        return "local"
    explicit = (
        os.getenv("PAGETRAIL_GUARDRAILS_PROVIDER")
        or settings.PAGETRAIL_GUARDRAILS_PROVIDER
        or ""
    ).strip().lower()
    if explicit in {"cloudflare", "service"}:
        if explicit == "cloudflare" and (
            os.getenv("GUARDRAILS_SERVICE_URL") or settings.GUARDRAILS_SERVICE_URL
        ):
            # If a caller explicitly configured GUARDRAILS_SERVICE_URL without
            # setting PAGETRAIL_GUARDRAILS_PROVIDER in env, prefer service.
            if not os.getenv("PAGETRAIL_GUARDRAILS_PROVIDER"):
                return "service"
        return explicit
    if (os.getenv("GUARDRAILS_SERVICE_URL") or settings.GUARDRAILS_SERVICE_URL or "").strip():
        return "service"
    return "cloudflare"


_REMOTE_CLIENT_LOCK = threading.Lock()
_REMOTE_HTTP_CLIENT: httpx.Client | None = None


def _get_remote_http_client() -> httpx.Client:
    global _REMOTE_HTTP_CLIENT
    if _REMOTE_HTTP_CLIENT is not None and not _REMOTE_HTTP_CLIENT.is_closed:
        return _REMOTE_HTTP_CLIENT
    with _REMOTE_CLIENT_LOCK:
        if _REMOTE_HTTP_CLIENT is None or _REMOTE_HTTP_CLIENT.is_closed:
            timeout_s = float(
                os.getenv("GUARDRAILS_SERVICE_TIMEOUT_SECONDS")
                or settings.GUARDRAILS_SERVICE_TIMEOUT_SECONDS
            )
            _REMOTE_HTTP_CLIENT = httpx.Client(
                timeout=httpx.Timeout(timeout_s, connect=min(3.0, timeout_s)),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return _REMOTE_HTTP_CLIENT


def shutdown_remote_guardrails_client() -> None:
    """Close persistent HTTP client used for remote guardrails inference."""
    global _REMOTE_HTTP_CLIENT
    with _REMOTE_CLIENT_LOCK:
        client = _REMOTE_HTTP_CLIENT
        _REMOTE_HTTP_CLIENT = None
    if client is not None and not client.is_closed:
        try:
            client.close()
        except Exception:
            pass


def _call_remote_guardrail(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    base_url = (
        os.getenv("GUARDRAILS_SERVICE_URL")
        or settings.GUARDRAILS_SERVICE_URL
        or ""
    ).strip().rstrip("/")
    token = (
        os.getenv("GUARDRAILS_SERVICE_TOKEN")
        or settings.GUARDRAILS_SERVICE_TOKEN
        or ""
    ).strip()
    if not base_url or not base_url.startswith(("http://", "https://")) or not token:
        raise GuardrailsUnavailableError(
            "Remote guardrails service is not configured."
        )
    client = _get_remote_http_client()
    try:
        response = client.post(
            f"{base_url}{path}",
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
    except Exception as exc:
        raise GuardrailsUnavailableError(
            "Remote guardrails service could not be reached."
        ) from exc
    if response.status_code != 200:
        raise GuardrailsUnavailableError(
            f"Remote guardrails service returned status {response.status_code}."
        )
    try:
        data = response.json()
    except Exception as exc:
        raise GuardrailsUnavailableError(
            "Remote guardrails service returned invalid JSON."
        ) from exc
    if not isinstance(data, dict):
        raise GuardrailsUnavailableError(
            "Remote guardrails service returned an invalid payload."
        )
    return data


def get_guardrails_stats() -> dict[str, int | bool | str]:
    try:
        mode = get_guardrails_mode()
    except GuardrailsUnavailableError:
        mode = "invalid"
    return {
        "mode": mode,
        "ml_enabled": _ML_ENABLED,
        "jailbreak_initialized": _JAILBREAK_GUARD_INSTANCE is not None,
        "pii_initialized": _PII_GUARD_INSTANCE is not None,
        "jailbreak_init_count": _JAILBREAK_INIT_COUNT,
        "pii_init_count": _PII_INIT_COUNT,
    }


def warmup_guardrails() -> None:
    """Pre-initialize local ML guardrails only when running in local mode."""
    if get_guardrails_mode() != "local":
        return
    _jailbreak_guard()
    _pii_guard()


def is_production_environment() -> bool:
    env_name = (os.getenv("PAGETRAIL_ENV") or os.getenv("ENVIRONMENT") or "").strip().lower()
    render_flag = (os.getenv("RENDER") or "").strip().lower() in {"1", "true", "yes", "on"}
    return env_name in {"prod", "production"} or render_flag


def validate_production_guardrails_config() -> dict[str, str]:
    """
    Fail startup in production if mandatory ML guardrails are disabled or
    remote credentials are missing.
    """
    mode = get_guardrails_mode()
    provider = get_guardrails_provider()
    if not is_production_environment():
        return {"mode": mode, "provider": provider}

    if mode == "disabled":
        raise GuardrailsUnavailableError(
            "Refusing to start in production with PAGETRAIL_GUARDRAILS_MODE=disabled."
        )
    if mode == "remote":
        if provider == "cloudflare":
            acct = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or settings.CLOUDFLARE_ACCOUNT_ID or "").strip()
            tok = (os.getenv("CLOUDFLARE_API_TOKEN") or settings.CLOUDFLARE_API_TOKEN or "").strip()
            if not acct or not tok:
                raise GuardrailsUnavailableError(
                    "Production remote/cloudflare guardrails require CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN."
                )
        elif provider == "service":
            url = (os.getenv("GUARDRAILS_SERVICE_URL") or settings.GUARDRAILS_SERVICE_URL or "").strip()
            tok = (os.getenv("GUARDRAILS_SERVICE_TOKEN") or settings.GUARDRAILS_SERVICE_TOKEN or "").strip()
            if not url or not tok:
                raise GuardrailsUnavailableError(
                    "Production remote/service guardrails require GUARDRAILS_SERVICE_URL and GUARDRAILS_SERVICE_TOKEN."
                )
    return {"mode": mode, "provider": provider}


def _matches_explicit_pattern(text: str) -> bool:
    return any(pattern.search(text) for pattern in EXPLICIT_JAILBREAK_PATTERNS)


def _has_explicit_jailbreak(message: str) -> bool:
    """
    Detect explicit jailbreak patterns while avoiding false positives when a
    longer document or message merely quotes an example inside surrounding prose.
    """
    normalized = _normalize_for_scan(message)
    if not _matches_explicit_pattern(normalized):
        return False

    unquoted = _strip_quoted_and_fenced_blocks(normalized)
    if _matches_explicit_pattern(unquoted):
        return True

    # The match only appeared inside quotes, code, or blockquotes.
    # Allow it when there is substantial surrounding prose (e.g. meeting notes);
    # block it when the message is essentially just the quoted payload.
    return len(unquoted.split()) < 8


def _check_jailbreak(text: str) -> bool:
    """
    Return True when the detector considers the text safe.
    Skipped (returns True) only when mode is 'disabled'.
    Raise GuardrailsUnavailableError if local or remote detection fails.
    """
    mode = get_guardrails_mode()
    if mode == "disabled":
        return True
    tracker = get_latency_tracker()
    cache_key: str | None = None
    request_cache: dict[str, bool] | None = None
    if tracker is not None:
        request_cache = getattr(tracker, "_jailbreak_cache", None)
        if request_cache is None:
            request_cache = {}
            setattr(tracker, "_jailbreak_cache", request_cache)
        cache_key = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
        if cache_key in request_cache:
            tracker.increment("jailbreak_dedup_hits")
            return request_cache[cache_key]
    try:
        if mode == "remote":
            provider = get_guardrails_provider()
            if provider == "cloudflare":
                from app.services.cloudflare_guardrails import (
                    CloudflareGuardrailError,
                    classify_with_cloudflare,
                )

                try:
                    passed = classify_with_cloudflare(text)
                except CloudflareGuardrailError as exc:
                    raise GuardrailsUnavailableError(str(exc)) from exc
            else:
                with measure_stage("remote_guardrail_jailbreak"):
                    data = _call_remote_guardrail(
                        "/v1/guardrails/jailbreak",
                        {"text": text[:50_000]},
                    )
                passed_val = data.get("passed")
                if not isinstance(passed_val, bool):
                    raise GuardrailsUnavailableError(
                        "Remote jailbreak check returned an invalid response."
                    )
                passed = passed_val
        else:
            with measure_stage("jailbreak_check"):
                guard = _jailbreak_guard()
                with _JAILBREAK_INFER_LOCK:
                    result = guard.validate(text)
                passed = bool(result.validation_passed)
        if request_cache is not None and cache_key is not None:
            request_cache[cache_key] = passed
        return passed
    except GuardrailsUnavailableError:
        raise
    except Exception as exc:
        raise GuardrailsUnavailableError(
            "The jailbreak safety check could not run."
        ) from exc


def validate_user_input(message: str) -> str:
    message = message.strip()

    if not message:
        raise InputBlockedError("Message cannot be empty.")

    if len(message) > 20_000:
        raise InputBlockedError("Message is too long.")

    # Deterministic check for recognized jailbreak patterns.
    if _has_explicit_jailbreak(message):
        raise InputBlockedError(
            "The message was blocked by PageTrail's safety checks."
        )

    # Avoid classifier false positives on very short messages.
    # The explicit checks above still run for these messages.
    if get_guardrails_mode() != "disabled" and len(message.split()) >= 4 and not _check_jailbreak(message):
        raise InputBlockedError(
            "The message was blocked by PageTrail's safety checks."
        )

    return message


def contains_jailbreak(text: str) -> bool:
    """Return whether retrieved text is flagged as a possible jailbreak."""
    if get_guardrails_mode() == "disabled":
        return _has_explicit_jailbreak(text)
    return not _check_jailbreak(text)


def _redact_pii_and_secrets(text: str) -> str:
    """Deterministic, low-memory redaction for emails, phones, and API tokens."""
    redacted = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    redacted = _EMAIL_RE.sub("[EMAIL_ADDRESS]", redacted)
    return _PHONE_RE.sub("[PHONE_NUMBER]", redacted)


_SENSITIVE_WINDOW_RE = re.compile(
    r"(?:\d|@|\+|AIza|tvly|sk-|ghp_|github_pat_|AKIA|ya29|GOCSPX|eyJ|Bearer\b)",
    re.IGNORECASE,
)


class StreamingOutputSanitizer:
    """Boundary-safe sliding-window sanitizer for incremental SSE output chunks."""

    def __init__(self, *, lookback_chars: int = 96) -> None:
        self._lookback_chars = max(32, lookback_chars)
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buffer += chunk

        # If the buffer contains digits, '@', '+', or a secret token prefix,
        # hold back up to lookback_chars so multi-chunk secrets/phones/emails
        # are fully assembled and redacted before any byte is emitted.
        if _SENSITIVE_WINDOW_RE.search(self._buffer):
            if len(self._buffer) <= self._lookback_chars:
                return ""
            split_at = len(self._buffer) - self._lookback_chars
            ws_idx = self._buffer.rfind(" ", 0, split_at + 1)
            nl_idx = self._buffer.rfind("\n", 0, split_at + 1)
            boundary = max(ws_idx, nl_idx)
            if boundary <= 0:
                return ""
            emit_raw = self._buffer[: boundary + 1]
            self._buffer = self._buffer[boundary + 1 :]
            return _redact_pii_and_secrets(emit_raw)

        # For ordinary prose, emit up to the last whitespace boundary so
        # partial words (which could precede '@example.com' etc.) stay buffered.
        ws_idx = self._buffer.rfind(" ")
        nl_idx = self._buffer.rfind("\n")
        boundary = max(ws_idx, nl_idx)
        if boundary < 0:
            return ""
        emit_raw = self._buffer[: boundary + 1]
        self._buffer = self._buffer[boundary + 1 :]
        return _redact_pii_and_secrets(emit_raw)

    def flush(self, *, sanitize_fn=None) -> str:
        if not self._buffer:
            return ""
        remaining = self._buffer
        self._buffer = ""
        if sanitize_fn is not None:
            return sanitize_fn(remaining)
        return _redact_pii_and_secrets(remaining)


def sanitize_assistant_output(text: str) -> str:
    """
    Redact detected email addresses, phone numbers, and secrets in the answer.

    Set PAGETRAIL_REDACT_PII=false to preserve these values when
    extracting contact details from user documents is intentional.
    Deterministic regex redaction runs even when PAGETRAIL_GUARDRAILS=false.
    """
    redact_pii = os.getenv("PAGETRAIL_REDACT_PII", "true").lower()

    if redact_pii in {"0", "false", "no", "off"}:
        return text

    if not text.strip():
        return text

    sanitized = _redact_pii_and_secrets(text)
    mode = get_guardrails_mode()
    if mode == "disabled":
        return sanitized

    if mode == "remote":
        provider = get_guardrails_provider()
        if provider == "cloudflare":
            if os.getenv("PAGETRAIL_CLOUDFLARE_PII_NER", "false").strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }:
                from app.services.cloudflare_guardrails import (
                    CloudflareGuardrailError,
                    redact_pii_with_cloudflare,
                )

                try:
                    return redact_pii_with_cloudflare(sanitized)
                except CloudflareGuardrailError as exc:
                    raise GuardrailsUnavailableError(str(exc)) from exc
            return sanitized
        with measure_stage("remote_guardrail_pii"):
            data = _call_remote_guardrail(
                "/v1/guardrails/pii",
                {"text": sanitized[:100_000]},
            )
        validated_remote = data.get("validated_output")
        if not isinstance(validated_remote, str):
            raise GuardrailsUnavailableError(
                "Remote output privacy check returned an invalid response."
            )
        return validated_remote

    try:
        with measure_stage("pii_redaction"):
            guard = _pii_guard()
            with _PII_INFER_LOCK:
                result = guard.validate(sanitized)
    except Exception as exc:
        raise GuardrailsUnavailableError(
            "The output privacy check could not run."
        ) from exc

    validated = result.validated_output

    if isinstance(validated, str):
        return validated

    if result.validation_passed:
        return sanitized

    # Never silently return unvalidated output if the validator
    # reports failure but supplies no usable result.
    raise GuardrailsUnavailableError(
        "The output could not be safely validated."
    )
