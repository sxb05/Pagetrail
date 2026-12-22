from __future__ import annotations

import logging
import os
import socket
import threading
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger("pagetrail.telemetry")

_TELEMETRY_LOCK = threading.Lock()
_TELEMETRY_CONFIGURED = False
_TELEMETRY_STATUS: dict[str, Any] = {
    "configured": False,
    "mode": "disabled",
    "endpoint": None,
    "warning": None,
}
_TRACER_PROVIDER: Any = None


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def validate_otlp_endpoint(endpoint: str | None) -> tuple[bool, str | None]:
    """Validate an OTLP HTTP/gRPC endpoint URL and resolve its hostname once."""
    if not endpoint or not endpoint.strip():
        return False, "OTEL_EXPORTER_OTLP_ENDPOINT is not set."
    parsed = urlparse(endpoint.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, f"Invalid OTLP endpoint URL: {endpoint!r}"
    try:
        socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as exc:
        return False, f"OTLP endpoint host {parsed.hostname!r} could not be resolved: {exc}"
    return True, None


def _disable_guardrails_hub_telemetry() -> None:
    """
    Prevent guardrails-ai from creating an unconfigured OTLPSpanExporter to its
    hardcoded AWS endpoint unless explicitly opted in.
    """
    if _is_truthy(os.getenv("PAGETRAIL_GUARDRAILS_HUB_TELEMETRY")):
        return
    try:
        from guardrails.settings import settings as gr_settings

        gr_settings.disable_tracing = True
        if getattr(gr_settings, "rc", None) is not None:
            gr_settings.rc.enable_metrics = False
    except Exception:
        pass

    try:
        from guardrails.utils import hub_telemetry_utils

        hub_cls = hub_telemetry_utils.HubTelemetry
        if getattr(hub_cls, "_pagetrail_patched", False):
            return

        def _noop_initialize_tracer(
            self,
            service_name: str,
            tracer_name: str,
            export_locally: bool,
            *,
            enabled: bool | None = None,
        ) -> None:
            self._enabled = False
            self._carrier = {}
            self._service_name = service_name
            self._endpoint = None
            self._tracer_name = tracer_name
            self._resource = None
            self._tracer_provider = None
            self._processor = None
            self._tracer = None
            self._prop = None

        hub_cls.initialize_tracer = _noop_initialize_tracer  # type: ignore[method-assign]
        hub_cls._pagetrail_patched = True  # type: ignore[attr-defined]
        if hub_cls._instance is not None:
            hub_cls._instance._enabled = False
            hub_cls._instance._tracer = None
    except Exception:
        pass


def configure_telemetry(*, force: bool = False) -> dict[str, Any]:
    """Configure OpenTelemetry once per worker process with bounded timeouts."""
    global _TELEMETRY_CONFIGURED, _TRACER_PROVIDER
    with _TELEMETRY_LOCK:
        if _TELEMETRY_CONFIGURED and not force:
            return dict(_TELEMETRY_STATUS)

        _disable_guardrails_hub_telemetry()

        mode = os.getenv("PAGETRAIL_OTEL_MODE", "auto").strip().lower()
        endpoint = (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip() or None
        timeout_s = max(0.5, min(float(os.getenv("PAGETRAIL_OTEL_TIMEOUT_SECONDS", "2.0")), 10.0))

        warning: str | None = None
        effective_mode = "disabled"

        if mode == "disabled" or _is_truthy(os.getenv("OTEL_SDK_DISABLED")):
            effective_mode = "disabled"
        elif mode == "console":
            effective_mode = "console"
        elif mode in {"otlp", "auto"}:
            if endpoint:
                ok, err = validate_otlp_endpoint(endpoint)
                if ok:
                    effective_mode = "otlp"
                else:
                    warning = f"OpenTelemetry OTLP disabled: {err}"
                    logger.warning(warning)
                    effective_mode = "disabled"
            elif mode == "otlp":
                warning = "OpenTelemetry OTLP mode requested but OTEL_EXPORTER_OTLP_ENDPOINT is unset; disabling exporter."
                logger.warning(warning)
                effective_mode = "disabled"
            else:
                effective_mode = "disabled"

        if effective_mode in {"otlp", "console"}:
            try:
                from opentelemetry import trace
                from opentelemetry.sdk.resources import SERVICE_NAME, Resource
                from opentelemetry.sdk.trace import TracerProvider
                from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

                resource = Resource(attributes={SERVICE_NAME: "pagetrail-backend"})
                provider = TracerProvider(resource=resource)
                if effective_mode == "console":
                    exporter = ConsoleSpanExporter()
                else:
                    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

                    exporter = OTLPSpanExporter(endpoint=endpoint, timeout=timeout_s)
                processor = BatchSpanProcessor(
                    exporter,
                    max_queue_size=512,
                    schedule_delay_millis=5000,
                    export_timeout_millis=int(timeout_s * 1000),
                )
                provider.add_span_processor(processor)
                trace.set_tracer_provider(provider)
                _TRACER_PROVIDER = provider
            except Exception as exc:
                warning = f"OpenTelemetry initialization failed cleanly: {exc}"
                logger.warning(warning)
                effective_mode = "disabled"
                _TRACER_PROVIDER = None

        _TELEMETRY_STATUS.update(
            {
                "configured": True,
                "mode": effective_mode,
                "endpoint": endpoint if effective_mode == "otlp" else None,
                "warning": warning,
            }
        )
        _TELEMETRY_CONFIGURED = True
        return dict(_TELEMETRY_STATUS)


def get_telemetry_status() -> dict[str, Any]:
    return dict(_TELEMETRY_STATUS)


def shutdown_telemetry(timeout_seconds: float = 2.0) -> None:
    """Flush and shut down any configured tracer provider within a bounded deadline."""
    global _TRACER_PROVIDER
    provider = _TRACER_PROVIDER
    if provider is None:
        return
    try:
        done = threading.Event()

        def _do_shutdown() -> None:
            try:
                provider.shutdown()
            except Exception:
                pass
            finally:
                done.set()

        t = threading.Thread(target=_do_shutdown, daemon=True)
        t.start()
        done.wait(timeout=max(0.1, timeout_seconds))
    except Exception:
        pass
    finally:
        _TRACER_PROVIDER = None

