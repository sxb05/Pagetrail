from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import IntegrationConnection, IntegrationProvider, User
from app.services.project_operations import ensure_personal_organization


@dataclass(frozen=True)
class ExternalProviderSpec:
    provider: str
    display_name: str
    access_mode: str
    required_scopes: tuple[str, ...]
    env_requirements: tuple[str, ...]
    implemented_sync: bool


EXTERNAL_PROVIDER_SPECS: tuple[ExternalProviderSpec, ...] = (
    ExternalProviderSpec(
        provider=IntegrationProvider.GITHUB.value,
        display_name="GitHub",
        access_mode="read_only",
        required_scopes=("metadata:read", "contents:read", "issues:read", "pull_requests:read", "actions:read"),
        env_requirements=("GITHUB_APP_ID", "GITHUB_APP_PRIVATE_KEY"),
        implemented_sync=True,
    ),
    ExternalProviderSpec(
        provider=IntegrationProvider.GOOGLE_CALENDAR.value,
        display_name="Google Calendar",
        access_mode="read_only",
        required_scopes=("https://www.googleapis.com/auth/calendar.readonly",),
        env_requirements=("GOOGLE_INTEGRATION_CLIENT_ID", "GOOGLE_INTEGRATION_CLIENT_SECRET"),
        implemented_sync=True,
    ),
    ExternalProviderSpec(
        provider=IntegrationProvider.GMAIL.value,
        display_name="Gmail",
        access_mode="read_only",
        required_scopes=("https://www.googleapis.com/auth/gmail.readonly",),
        env_requirements=("GOOGLE_INTEGRATION_CLIENT_ID", "GOOGLE_INTEGRATION_CLIENT_SECRET"),
        implemented_sync=True,
    ),
    ExternalProviderSpec(
        provider=IntegrationProvider.SLACK.value,
        display_name="Slack",
        access_mode="read_only",
        required_scopes=("channels:history", "channels:read"),
        env_requirements=("SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET"),
        implemented_sync=False,
    ),
    ExternalProviderSpec(
        provider="outlook",
        display_name="Microsoft Outlook",
        access_mode="read_only",
        required_scopes=("Mail.Read", "Calendars.Read"),
        env_requirements=("MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET"),
        implemented_sync=False,
    ),
    ExternalProviderSpec(
        provider="teams",
        display_name="Microsoft Teams",
        access_mode="read_only",
        required_scopes=("ChannelMessage.Read.All",),
        env_requirements=("MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET"),
        implemented_sync=False,
    ),
)


def _has_env_setting(name: str) -> bool:
    return bool(getattr(settings, name, None))


def list_external_integration_providers(db: Session, user: User) -> list[dict[str, Any]]:
    """Return read-only external integration foundation status for the user's organization."""
    org = ensure_personal_organization(db, user)
    connections = (
        db.query(IntegrationConnection)
        .filter(IntegrationConnection.organization_id == org.id)
        .all()
    )
    by_provider = {conn.provider: conn for conn in connections}

    items: list[dict[str, Any]] = []
    for spec in EXTERNAL_PROVIDER_SPECS:
        conn = by_provider.get(spec.provider)
        missing_env = [key for key in spec.env_requirements if not _has_env_setting(key)]
        credentials_configured = len(missing_env) == 0
        if not credentials_configured:
            status_label = "missing_credentials"
        elif conn is not None and conn.connection_status == "active":
            status_label = "connected"
        elif spec.implemented_sync:
            status_label = "ready_to_connect"
        else:
            status_label = "oauth_setup_required"

        items.append(
            {
                "provider": spec.provider,
                "display_name": spec.display_name,
                "access_mode": spec.access_mode,
                "required_scopes": list(spec.required_scopes),
                "credentials_configured": credentials_configured,
                "missing_env": missing_env,
                "implemented_sync": spec.implemented_sync,
                "connection_status": conn.connection_status if conn else "not_connected",
                "external_account_name": conn.display_name if conn else None,
                "status": status_label,
            }
        )
    return items

