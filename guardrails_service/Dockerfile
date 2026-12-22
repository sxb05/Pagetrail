FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GUARDRAILS_WARMUP_ON_STARTUP=true \
    GUARDRAILS_MAX_CONCURRENCY=4

WORKDIR /app

COPY guardrails_service/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

ARG PRECACHE_GUARDRAILS_MODELS=false
RUN case "$(printf '%s' "$PRECACHE_GUARDRAILS_MODELS" | tr '[:upper:]' '[:lower:]')" in \
      true|1|yes|on) python -m guardrails_ai.detect_jailbreak.post_install ;; \
      *) echo "Skipping build-time model pre-cache" ;; \
    esac

COPY guardrails_service ./guardrails_service

EXPOSE 8081

# Provision >= 2.5-3.0 GiB RAM for 1 worker (measured ~2,057.58 MiB RSS after ML init).
CMD ["sh", "-c", "exec uvicorn guardrails_service.app:app --host 0.0.0.0 --port ${PORT:-8081} --workers 1 --log-level info"]

