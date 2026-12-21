# ── Stage 1: build the React frontend ────────────────────────────────────
FROM node:20-alpine AS frontend-build

WORKDIR /frontend

ARG VITE_GOOGLE_CLIENT_ID
ENV VITE_GOOGLE_CLIENT_ID=$VITE_GOOGLE_CLIENT_ID

COPY frontend/package*.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build


# ── Stage 2: Python backend ───────────────────────────────────────────────
FROM python:3.11-slim AS backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend

# Hybrid guardrails mode for 512 MB main backend deployment:
# - PAGETRAIL_GUARDRAILS_MODE=remote + PAGETRAIL_GUARDRAILS_PROVIDER=cloudflare
#   uses zero-cost Cloudflare Workers AI serverless inference alongside local
#   deterministic security/PII/secret checks (no 2+ GiB local ML models).
# - Set PAGETRAIL_GUARDRAILS_PROVIDER=service + GUARDRAILS_SERVICE_URL/TOKEN to
#   use the optional self-hosted guardrails_service container instead.
ENV PAGETRAIL_ENV=production \
    PAGETRAIL_GUARDRAILS_MODE=remote \
    PAGETRAIL_GUARDRAILS_PROVIDER=cloudflare \
    CLOUDFLARE_PROMPT_INJECTION_MODEL=@cf/meta/llama-3.1-8b-instruct-fast \
    PAGETRAIL_CLOUDFLARE_PII_NER=true \
    PAGETRAIL_GUARDRAILS=true

WORKDIR /app

COPY backend/requirements-prod.txt ./backend/requirements-prod.txt

RUN pip install --no-cache-dir -r backend/requirements-prod.txt

COPY backend ./backend

COPY --from=frontend-build /frontend/dist ./frontend/dist

RUN mkdir -p /app/uploads

EXPOSE 10000

# Use a single Uvicorn worker to stay inside the RAM budget on free-tier
# hosting (512 MB).  Increase workers on paid plans.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --log-level info"]
