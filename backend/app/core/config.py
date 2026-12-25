from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import REPO_ROOT


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # A full DATABASE_URL is sufficient. Discrete fields remain supported for
    # deployments that construct the URL from individual credentials.
    DATABASE_URL: str | None = None
    DATABASE_ADMIN_URL: str | None = None
    DATABASE_HOST: str | None = None
    DATABASE_PORT: int = 5432
    DATABASE_NAME: str | None = None
    DATABASE_USERNAME: str | None = None
    DATABASE_PASSWORD: str | None = None
    ALEMBIC_DATABASE_URL: str | None = None

    SECRET_KEY: str | None = None
    JWT_SECRET_KEY: str | None = None
    INTEGRATION_ENCRYPTION_KEY: str | None = None
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_INTEGRATION_CLIENT_ID: str | None = None
    GOOGLE_INTEGRATION_CLIENT_SECRET: str | None = None
    GOOGLE_INTEGRATION_REDIRECT_URI: str | None = None
    VITE_GOOGLE_CLIENT_ID: str | None = None

    SLACK_CLIENT_ID: str | None = None
    SLACK_CLIENT_SECRET: str | None = None
    SLACK_REDIRECT_URI: str | None = None

    MICROSOFT_CLIENT_ID: str | None = None
    MICROSOFT_CLIENT_SECRET: str | None = None
    MICROSOFT_TENANT_ID: str = "common"
    MICROSOFT_REDIRECT_URI: str | None = None

    # These integrations are used by individual features, not by the web
    # server's import/startup path. Missing keys should not stop port binding.
    GEMINI_API_KEY: str | None = None
    TAVILY_API_KEY: str | None = None
    SUPABASE_URL: str | None = None
    SUPABASE_PUBLISHABLE_KEY: str | None = None
    SUPABASE_SECRET_KEY: str | None = None
    SUPABASE_JWKS_URL: str | None = None

    GITHUB_APP_ID: str | None = None
    GITHUB_APP_SLUG: str | None = None
    GITHUB_APP_PRIVATE_KEY: str | None = None
    GITHUB_APP_CLIENT_ID: str | None = None
    GITHUB_APP_CALLBACK_URL: str | None = None
    GITHUB_API_BASE_URL: str = "https://api.github.com"
    GITHUB_SYNC_MAX_ISSUES: int = 1000
    GITHUB_SYNC_MAX_PRS: int = 1000
    GITHUB_SYNC_MAX_COMMITS: int = 100
    GITHUB_SYNC_TIMEOUT_SECONDS: float = 15.0
    GITHUB_SYNC_MAX_RETRIES: int = 3

    # Optional external LLM providers (none required for startup)
    CLOUDFLARE_API_TOKEN: str | None = None
    CLOUDFLARE_ACCOUNT_ID: str | None = None
    CLOUDFLARE_AI_BASE_URL: str = "https://api.cloudflare.com/client/v4"
    GROQ_API_KEY: str | None = None
    GROQ_BILLING_ACCEPTED: bool = False
    OPENROUTER_API_KEY: str | None = None
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"

    # Multi-provider LLM routing and failover policy
    LLM_FAILOVER_ENABLED: bool = True
    LLM_DEFAULT_MODEL_PREFERENCE: str = "gemini-3.1-flash-lite,gemini-2.5-flash"
    LLM_PROVIDER_PRIORITY: str = "gemini,cloudflare,groq,openrouter"
    LLM_GEMINI_FALLBACK_MODELS: str = "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-3.1-flash-lite"
    LLM_CLOUDFLARE_MODEL: str = "@cf/zai-org/glm-4.7-flash"
    LLM_GROQ_MODEL: str = "openai/gpt-oss-120b"
    LLM_OPENROUTER_MODEL: str = "openrouter/free"
    LLM_FALLBACK_MAX_ATTEMPTS: int = 5
    LLM_REQUEST_TIMEOUT_SECONDS: float = 30.0
    LLM_CIRCUIT_BREAKER_THRESHOLD: int = 3
    LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS: float = 60.0
    LLM_MODEL_DISCOVERY_ENABLED: bool = False
    LLM_MODEL_DISCOVERY_TTL_SECONDS: float = 300.0

    # Hybrid Guardrails Architecture (local | remote | disabled)
    PAGETRAIL_GUARDRAILS_MODE: str | None = None
    PAGETRAIL_GUARDRAILS_PROVIDER: str = "cloudflare"
    GUARDRAILS_SERVICE_URL: str | None = None
    GUARDRAILS_SERVICE_TOKEN: str | None = None
    GUARDRAILS_SERVICE_TIMEOUT_SECONDS: float = 10.0
    CLOUDFLARE_GUARDRAIL_MODEL: str = "@cf/meta/llama-guard-3-8b"
    CLOUDFLARE_PROMPT_GUARD_MODEL: str | None = None
    CLOUDFLARE_DAILY_NEURON_LIMIT: float = 10000.0


settings = Settings()
