from __future__ import annotations

import hmac
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("pagetrail.guardrails_service")

_JAILBREAK_INIT_LOCK = threading.Lock()
_JAILBREAK_INFER_LOCK = threading.Lock()
_JAILBREAK_GUARD = None

_PII_INIT_LOCK = threading.Lock()
_PII_INFER_LOCK = threading.Lock()
_PII_GUARD = None

_MAX_CONCURRENCY = max(1, int(os.getenv("GUARDRAILS_MAX_CONCURRENCY", "4")))
_QUEUE_TIMEOUT_S = max(0.5, float(os.getenv("GUARDRAILS_QUEUE_TIMEOUT_SECONDS", "5.0")))
_CONCURRENCY_SEMAPHORE = threading.BoundedSemaphore(_MAX_CONCURRENCY)


def _disable_hub_telemetry() -> None:
    try:
        from guardrails.settings import settings as gr_settings

        gr_settings.disable_tracing = True
        if getattr(gr_settings, "rc", None) is not None:
            gr_settings.rc.enable_metrics = False
    except Exception:
        pass


def _get_jailbreak_guard():
    global _JAILBREAK_GUARD
    if _JAILBREAK_GUARD is not None:
        return _JAILBREAK_GUARD
    with _JAILBREAK_INIT_LOCK:
        if _JAILBREAK_GUARD is None:
            _disable_hub_telemetry()
            from guardrails import Guard
            from guardrails_ai.detect_jailbreak import DetectJailbreak

            _JAILBREAK_GUARD = Guard().use(
                DetectJailbreak(threshold=0.9, on_fail="noop")
            )
        return _JAILBREAK_GUARD


def _get_pii_guard():
    global _PII_GUARD
    if _PII_GUARD is not None:
        return _PII_GUARD
    with _PII_INIT_LOCK:
        if _PII_GUARD is None:
            _disable_hub_telemetry()
            from guardrails import Guard
            from guardrails_ai.detect_pii import DetectPII

            _PII_GUARD = Guard().use(
                DetectPII(
                    pii_entities=["EMAIL_ADDRESS", "PHONE_NUMBER"],
                    on_fail="fix",
                )
            )
        return _PII_GUARD


def _expected_token() -> str:
    return (os.getenv("GUARDRAILS_SERVICE_TOKEN") or "").strip()


def require_service_auth(authorization: str | None = Header(default=None)) -> None:
    expected = _expected_token()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Guardrails inference service token is not configured.",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token.")
    provided = authorization[7:].strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid service token.")


class JailbreakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)


class JailbreakResponse(BaseModel):
    passed: bool
    latency_ms: float


class PiiRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)


class PiiResponse(BaseModel):
    validated_output: str
    redacted: bool
    latency_ms: float


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _disable_hub_telemetry()
    if os.getenv("GUARDRAILS_WARMUP_ON_STARTUP", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        logger.info("Warming up ML guardrails models")
        _get_jailbreak_guard()
        _get_pii_guard()
    yield
    logger.info("Guardrails inference service shutting down")


app = FastAPI(title="Pagetrail Guardrails Service", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, object]:
    if not _expected_token():
        raise HTTPException(status_code=503, detail="Service token not configured.")
    return {
        "status": "ready",
        "jailbreak_loaded": _JAILBREAK_GUARD is not None,
        "pii_loaded": _PII_GUARD is not None,
        "max_concurrency": _MAX_CONCURRENCY,
    }


@app.post("/v1/guardrails/jailbreak", response_model=JailbreakResponse, dependencies=[Depends(require_service_auth)])
def check_jailbreak(payload: JailbreakRequest) -> JailbreakResponse:
    if not _CONCURRENCY_SEMAPHORE.acquire(timeout=_QUEUE_TIMEOUT_S):
        raise HTTPException(status_code=503, detail="Guardrails service busy.")
    t0 = time.monotonic()
    try:
        guard = _get_jailbreak_guard()
        with _JAILBREAK_INFER_LOCK:
            result = guard.validate(payload.text)
        return JailbreakResponse(
            passed=bool(result.validation_passed),
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Jailbreak inference failed")
        raise HTTPException(status_code=503, detail="Jailbreak inference failed.") from exc
    finally:
        _CONCURRENCY_SEMAPHORE.release()


@app.post("/v1/guardrails/pii", response_model=PiiResponse, dependencies=[Depends(require_service_auth)])
def check_pii(payload: PiiRequest) -> PiiResponse:
    if not _CONCURRENCY_SEMAPHORE.acquire(timeout=_QUEUE_TIMEOUT_S):
        raise HTTPException(status_code=503, detail="Guardrails service busy.")
    t0 = time.monotonic()
    try:
        guard = _get_pii_guard()
        with _PII_INFER_LOCK:
            result = guard.validate(payload.text)
        validated = result.validated_output
        if not isinstance(validated, str):
            if result.validation_passed:
                validated = payload.text
            else:
                raise HTTPException(status_code=503, detail="PII validation failed.")
        return PiiResponse(
            validated_output=validated,
            redacted=validated != payload.text,
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("PII inference failed")
        raise HTTPException(status_code=503, detail="PII inference failed.") from exc
    finally:
        _CONCURRENCY_SEMAPHORE.release()

