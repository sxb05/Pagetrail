import os
import re
import unicodedata
from functools import lru_cache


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
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{4}(?!\w)"
)
_SECRET_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z\-_]{20,}|tvly-[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,})\b"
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


@lru_cache(maxsize=1)
def _jailbreak_guard():
    # Import transformer-backed validators only when ML checks are enabled
    # and a request actually needs them.
    from guardrails import Guard
    from guardrails_ai.detect_jailbreak import DetectJailbreak

    return Guard().use(
        DetectJailbreak(
            threshold=0.9,
            on_fail="noop",
        )
    )


@lru_cache(maxsize=1)
def _pii_guard():
    """Build and cache the local PII detector only when ML checks are enabled."""
    from guardrails import Guard
    from guardrails_ai.detect_pii import DetectPII

    return Guard().use(
        DetectPII(
            pii_entities=["EMAIL_ADDRESS", "PHONE_NUMBER"],
            on_fail="fix",
        )
    )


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
    Skipped (returns True) when PAGETRAIL_GUARDRAILS=false.
    Raise an error if the detector itself fails.
    """
    if not _ML_ENABLED:
        return True
    try:
        result = _jailbreak_guard().validate(text)
        return bool(result.validation_passed)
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
    if _ML_ENABLED and len(message.split()) >= 4 and not _check_jailbreak(message):
        raise InputBlockedError(
            "The message was blocked by PageTrail's safety checks."
        )

    return message


def contains_jailbreak(text: str) -> bool:
    """Return whether retrieved text is flagged as a possible jailbreak."""
    if not _ML_ENABLED:
        return _has_explicit_jailbreak(text)
    return not _check_jailbreak(text)


def _redact_pii_and_secrets(text: str) -> str:
    """Deterministic, low-memory redaction for emails, phones, and API tokens."""
    redacted = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    redacted = _EMAIL_RE.sub("[EMAIL_ADDRESS]", redacted)
    return _PHONE_RE.sub("[PHONE_NUMBER]", redacted)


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
    if not _ML_ENABLED:
        return sanitized

    try:
        result = _pii_guard().validate(sanitized)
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
