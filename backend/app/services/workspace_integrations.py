from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    AgentApproval,
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    AuditLog,
    GitHubCommit,
    GitHubIssue,
    GitHubPullRequest,
    GitHubPullRequestReview,
    IntegrationConnection,
    IntegrationInstallState,
    IntegrationProvider,
    IntegrationRepository,
    MeetingNote,
    Project,
    Task,
    User,
)
from app.services.guardrails import _redact_pii_and_secrets, contains_jailbreak
from app.services.project_operations import ensure_personal_organization, get_project

logger = logging.getLogger("pagetrail.workspace_integrations")

PROVIDER_STATUSES = frozenset(
    {
        "not_configured",
        "authorization_pending",
        "connected",
        "syncing",
        "healthy",
        "expired",
        "revoked",
        "error",
    }
)

_PKCE_CACHE: dict[str, tuple[str, float]] = {}
_OAUTH_STATE_TTL_MINUTES = 15
_HTTP_TIMEOUT_SECONDS = 15.0


def _derive_fernet(raw_secret: str) -> Fernet:
    digest = hashlib.sha256(raw_secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _fernet_instance() -> MultiFernet:
    from app.services.guardrails import is_production_environment

    primary = (
        os.getenv("INTEGRATION_ENCRYPTION_KEY")
        or settings.INTEGRATION_ENCRYPTION_KEY
        or ""
    ).strip()
    if not primary:
        if is_production_environment():
            raise ValueError(
                "INTEGRATION_ENCRYPTION_KEY is required in production to encrypt/decrypt OAuth tokens."
            )
        primary = (
            os.getenv("JWT_SECRET_KEY")
            or settings.JWT_SECRET_KEY
            or os.getenv("SECRET_KEY")
            or settings.SECRET_KEY
            or "pagetrail-dev-fallback-secret-key-change-me"
        )
    fernets = [_derive_fernet(primary)]
    previous = (os.getenv("INTEGRATION_ENCRYPTION_PREVIOUS_KEY") or "").strip()
    if previous:
        fernets.append(_derive_fernet(previous))
    return MultiFernet(fernets)


def validate_production_integrations_config() -> None:
    """Ensure a stable integration encryption key is configured in production."""
    from app.services.guardrails import is_production_environment

    if not is_production_environment():
        return
    primary = (
        os.getenv("INTEGRATION_ENCRYPTION_KEY")
        or settings.INTEGRATION_ENCRYPTION_KEY
        or ""
    ).strip()
    if not primary or len(primary) < 16:
        raise RuntimeError(
            "Production requires a stable INTEGRATION_ENCRYPTION_KEY (>= 16 chars) for OAuth credentials."
        )
    # If Google integration client ID is partially configured without secret (or vice versa),
    # log a clear warning rather than failing Google Sign-In or app startup.
    g_id = (os.getenv("GOOGLE_INTEGRATION_CLIENT_ID") or settings.GOOGLE_INTEGRATION_CLIENT_ID or "").strip()
    g_sec = (os.getenv("GOOGLE_INTEGRATION_CLIENT_SECRET") or settings.GOOGLE_INTEGRATION_CLIENT_SECRET or "").strip()
    if bool(g_id) != bool(g_sec):
        logger.warning(
            "Partial Google integration OAuth config detected: both GOOGLE_INTEGRATION_CLIENT_ID and GOOGLE_INTEGRATION_CLIENT_SECRET are required."
        )


def encrypt_oauth_credentials(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    token = _fernet_instance().encrypt(serialized).decode("ascii")
    return f"enc:v1:{token}"


def decrypt_oauth_credentials(credential_reference: str | None) -> dict[str, Any]:
    if not credential_reference or not credential_reference.startswith("enc:v1:"):
        raise ValueError("Missing or invalid encrypted credential reference.")
    raw_token = credential_reference[len("enc:v1:") :].encode("ascii")
    try:
        decrypted = _fernet_instance().decrypt(raw_token)
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt integration credentials.") from exc
    data = json.loads(decrypted.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Corrupted integration credential payload.")
    return data


def _hash_state(state_token: str) -> str:
    return hashlib.sha256(state_token.encode("utf-8")).hexdigest()


def _create_oauth_state(
    db: Session,
    *,
    user_id: int,
    organization_id: int,
    project_id: int | None,
    provider: str,
    use_pkce: bool = True,
) -> tuple[str, str | None]:
    raw_state = secrets.token_urlsafe(32)
    state_hash = _hash_state(raw_state)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=_OAUTH_STATE_TTL_MINUTES)
    row = IntegrationInstallState(
        state_token_hash=state_hash,
        organization_id=organization_id,
        project_id=project_id,
        user_id=user_id,
        provider=provider,
        expires_at=expires_at,
    )
    db.add(row)
    db.commit()

    code_challenge: str | None = None
    if use_pkce:
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        _PKCE_CACHE[state_hash] = (verifier, time.monotonic() + _OAUTH_STATE_TTL_MINUTES * 60)
    return raw_state, code_challenge


def _consume_oauth_state(
    db: Session,
    *,
    state_token: str,
    user_id: int,
    provider: str,
) -> tuple[IntegrationInstallState, str | None]:
    state_hash = _hash_state(state_token)
    row = (
        db.query(IntegrationInstallState)
        .filter(
            IntegrationInstallState.state_token_hash == state_hash,
            IntegrationInstallState.user_id == user_id,
            IntegrationInstallState.provider == provider,
        )
        .first()
    )
    if row is None:
        raise ValueError("Invalid OAuth state token.")
    if row.used_at is not None:
        raise ValueError("OAuth state token has already been used.")
    now = datetime.now(timezone.utc)
    exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
    if exp < now:
        raise ValueError("OAuth state token has expired.")
    row.used_at = now
    db.commit()
    pkce_entry = _PKCE_CACHE.pop(state_hash, None)
    verifier = pkce_entry[0] if pkce_entry and pkce_entry[1] >= time.monotonic() else None
    if provider in {IntegrationProvider.GOOGLE_CALENDAR.value, IntegrationProvider.GMAIL.value} and not verifier:
        raise ValueError("PKCE code verifier missing or expired for OAuth callback.")
    return row, verifier


def _request_with_rate_limit(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    max_retries: int = 2,
) -> httpx.Response:
    with httpx.Client(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        for attempt in range(max_retries + 1):
            resp = client.request(
                method,
                url,
                headers=headers,
                params=params,
                data=data,
                json=json_body,
            )
            if resp.status_code != 429 or attempt == max_retries:
                return resp
            retry_after = resp.headers.get("Retry-After")
            delay = min(3.0, float(retry_after)) if retry_after and retry_after.isdigit() else 0.5 * (attempt + 1)
            time.sleep(delay)
    raise RuntimeError("Unreachable rate-limit loop")


@dataclass(frozen=True)
class ProviderCapabilities:
    provider: str
    display_name: str
    scopes: tuple[str, ...]
    supports_pkce: bool
    supports_incremental_sync: bool
    env_keys: tuple[str, ...]


class ExternalIntegrationAdapter:
    """Unified provider abstraction for Chapter 05 workspace integrations."""

    capabilities: ProviderCapabilities

    def is_configured(self) -> bool:
        return all(bool(getattr(settings, k, None) or os.getenv(k)) for k in self.capabilities.env_keys)

    def missing_env(self) -> list[str]:
        return [k for k in self.capabilities.env_keys if not (getattr(settings, k, None) or os.getenv(k))]

    def build_authorize_url(
        self,
        db: Session,
        *,
        user: User,
        project_id: int | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def exchange_code(
        self,
        db: Session,
        *,
        user: User,
        code: str,
        state: str,
    ) -> IntegrationConnection:
        raise NotImplementedError

    def refresh_credentials(self, db: Session, conn: IntegrationConnection) -> dict[str, Any]:
        raise NotImplementedError

    def disconnect(self, db: Session, conn: IntegrationConnection, user: User) -> None:
        conn.connection_status = "revoked"
        conn.credential_reference = "revoked"
        meta = dict(conn.granted_scopes or {}) if isinstance(conn.granted_scopes, dict) else {}
        meta["status_detail"] = "revoked"
        conn.granted_scopes = meta
        db.add(
            AuditLog(
                organization_id=conn.organization_id,
                actor_id=user.id,
                action=f"integration.{self.capabilities.provider}.disconnect",
                resource_type="integration_connection",
                resource_id=str(conn.id),
                before_state={"provider": self.capabilities.provider},
            )
        )
        db.commit()


def _conn_meta(conn: IntegrationConnection) -> dict[str, Any]:
    if isinstance(conn.granted_scopes, dict):
        return dict(conn.granted_scopes)
    if isinstance(conn.granted_scopes, list):
        return {"scopes": list(conn.granted_scopes)}
    return {}


def _save_synced_events(
    db: Session,
    *,
    organization_id: int,
    project_id: int,
    user_id: int,
    provider: str,
    events: list[dict[str, Any]],
) -> tuple[AgentRun, int]:
    """Persist incremental external signals into AgentRun + AgentEvent idempotently."""
    now = datetime.now(timezone.utc)
    run = AgentRun(
        organization_id=organization_id,
        project_id=project_id,
        requested_by=user_id,
        goal=f"sync:{provider}:project:{project_id}",
        status=AgentRunStatus.COMPLETED,
        started_at=now,
        completed_at=now,
        result={"provider": provider, "event_count": len(events), "synced_at": now.isoformat()},
    )
    db.add(run)
    db.flush()

    existing_ids: set[str] = set()
    prior_events = (
        db.query(AgentEvent)
        .join(AgentRun, AgentEvent.agent_run_id == AgentRun.id)
        .filter(
            AgentRun.organization_id == organization_id,
            AgentRun.project_id == project_id,
            AgentEvent.event_type == f"external.{provider}",
        )
        .all()
    )
    for row in prior_events:
        payload = row.event_payload if isinstance(row.event_payload, dict) else {}
        ext_id = payload.get("external_source_id")
        if isinstance(ext_id, str):
            existing_ids.add(ext_id)

    inserted = 0
    seq = 1
    for item in events:
        ext_id = str(item.get("external_source_id") or "")
        if not ext_id or ext_id in existing_ids:
            continue
        raw_text = json.dumps(item, ensure_ascii=False, default=str)
        text_fields = " ".join(
            str(item.get(k) or "")
            for k in ("title", "summary", "description", "evidence")
            if item.get(k)
        )
        if text_fields and contains_jailbreak(text_fields):
            item = {
                "external_source_id": ext_id,
                "provider": provider,
                "project_id": project_id,
                "summary": "[Withheld external content due to safety screening]",
                "timestamp": item.get("timestamp"),
                "source_url": item.get("source_url"),
                "withheld": True,
                "synced_at": now.isoformat(),
            }
        else:
            item = json.loads(_redact_pii_and_secrets(raw_text))
            item["synced_at"] = now.isoformat()
            item["project_id"] = project_id
            item["provider"] = provider

        db.add(
            AgentEvent(
                agent_run_id=run.id,
                event_type=f"external.{provider}",
                event_payload=item,
                sequence_number=seq,
            )
        )
        existing_ids.add(ext_id)
        inserted += 1
        seq += 1

    db.commit()
    return run, inserted


class _GoogleOAuthBase(ExternalIntegrationAdapter):
    def _client_id(self) -> str:
        return (
            os.getenv("GOOGLE_INTEGRATION_CLIENT_ID")
            or settings.GOOGLE_INTEGRATION_CLIENT_ID
            or ""
        ).strip()

    def _client_secret(self) -> str:
        return (
            os.getenv("GOOGLE_INTEGRATION_CLIENT_SECRET")
            or settings.GOOGLE_INTEGRATION_CLIENT_SECRET
            or ""
        ).strip()

    def _redirect_uri(self) -> str:
        return (
            os.getenv("GOOGLE_INTEGRATION_REDIRECT_URI")
            or settings.GOOGLE_INTEGRATION_REDIRECT_URI
            or "http://localhost:5173/integrations/google/callback"
        ).strip()

    def build_authorize_url(
        self,
        db: Session,
        *,
        user: User,
        project_id: int | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            raise ValueError(f"Missing Google OAuth settings: {', '.join(self.missing_env())}")
        org = ensure_personal_organization(db, user)
        if project_id is not None:
            get_project(db, project_id, user)
        state, challenge = _create_oauth_state(
            db,
            user_id=user.id,
            organization_id=org.id,
            project_id=project_id,
            provider=self.capabilities.provider,
            use_pkce=True,
        )
        params = {
            "client_id": self._client_id(),
            "redirect_uri": self._redirect_uri(),
            "response_type": "code",
            "scope": " ".join(self.capabilities.scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return {
            "provider": self.capabilities.provider,
            "authorize_url": f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}",
            "state": state,
            "scopes": list(self.capabilities.scopes),
        }

    def exchange_code(
        self,
        db: Session,
        *,
        user: User,
        code: str,
        state: str,
    ) -> IntegrationConnection:
        if not self.is_configured():
            raise ValueError(f"Missing Google OAuth settings: {', '.join(self.missing_env())}")
        state_row, verifier = _consume_oauth_state(
            db,
            state_token=state,
            user_id=user.id,
            provider=self.capabilities.provider,
        )
        token_data: dict[str, Any] = {
            "code": code,
            "client_id": self._client_id(),
            "client_secret": self._client_secret(),
            "redirect_uri": self._redirect_uri(),
            "grant_type": "authorization_code",
        }
        if verifier:
            token_data["code_verifier"] = verifier

        resp = _request_with_rate_limit("POST", "https://oauth2.googleapis.com/token", data=token_data)
        if resp.status_code != 200:
            raise ValueError(f"Google OAuth token exchange failed ({resp.status_code}).")
        tok = resp.json()
        access_token = tok.get("access_token")
        if not access_token:
            raise ValueError("Google OAuth response missing access_token.")

        expires_in = int(tok.get("expires_in") or 3600)
        creds = {
            "access_token": access_token,
            "refresh_token": tok.get("refresh_token"),
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(),
            "scope": tok.get("scope") or " ".join(self.capabilities.scopes),
        }
        ext_acct_id = f"google-user-{user.id}"
        conn = (
            db.query(IntegrationConnection)
            .filter(
                IntegrationConnection.organization_id == state_row.organization_id,
                IntegrationConnection.provider == self.capabilities.provider,
                IntegrationConnection.external_account_id == ext_acct_id,
            )
            .first()
        )
        meta = {
            "scopes": str(creds["scope"]).split(),
            "status_detail": "connected",
            "project_ids": [state_row.project_id] if state_row.project_id else [],
            "selected_calendars": ["primary"],
            "selected_channels": [],
            "mail_query_filters": [],
            "sync_cursor": None,
            "last_sync_at": None,
            "last_error": None,
        }
        if conn is None:
            conn = IntegrationConnection(
                organization_id=state_row.organization_id,
                connected_by=user.id,
                provider=self.capabilities.provider,
                external_account_id=ext_acct_id,
                external_account_type="google_account",
                display_name=user.username,
                granted_scopes=meta,
                connection_status="active",
                credential_reference=encrypt_oauth_credentials(creds),
            )
            db.add(conn)
        else:
            existing_meta = _conn_meta(conn)
            if state_row.project_id and state_row.project_id not in existing_meta.get("project_ids", []):
                existing_meta.setdefault("project_ids", []).append(state_row.project_id)
            existing_meta["scopes"] = meta["scopes"]
            existing_meta["status_detail"] = "connected"
            existing_meta["last_error"] = None
            conn.granted_scopes = existing_meta
            conn.connection_status = "active"
            conn.credential_reference = encrypt_oauth_credentials(creds)
        db.commit()
        db.refresh(conn)
        return conn

    def refresh_credentials(self, db: Session, conn: IntegrationConnection) -> dict[str, Any]:
        creds = decrypt_oauth_credentials(conn.credential_reference)
        exp_raw = creds.get("expires_at")
        if exp_raw:
            exp = datetime.fromisoformat(str(exp_raw))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > datetime.now(timezone.utc) + timedelta(seconds=60):
                return creds
        refresh_token = creds.get("refresh_token")
        if not refresh_token:
            conn.connection_status = "expired"
            db.commit()
            raise ValueError("OAuth access token expired and no refresh token is available.")
        resp = _request_with_rate_limit(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": self._client_id(),
                "client_secret": self._client_secret(),
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            conn.connection_status = "expired"
            db.commit()
            raise ValueError(f"Google OAuth token refresh failed ({resp.status_code}).")
        tok = resp.json()
        creds["access_token"] = tok["access_token"]
        creds["expires_at"] = (
            datetime.now(timezone.utc) + timedelta(seconds=int(tok.get("expires_in") or 3600))
        ).isoformat()
        conn.credential_reference = encrypt_oauth_credentials(creds)
        conn.connection_status = "active"
        db.commit()
        return creds

    def disconnect(self, db: Session, conn: IntegrationConnection, user: User) -> None:
        revocation_error: str | None = None
        try:
            creds = decrypt_oauth_credentials(conn.credential_reference)
            token = creds.get("refresh_token") or creds.get("access_token")
            if token:
                resp = _request_with_rate_limit(
                    "POST",
                    "https://oauth2.googleapis.com/revoke",
                    data={"token": token},
                )
                if resp.status_code not in {200, 400}:
                    revocation_error = f"Google token revocation returned HTTP {resp.status_code}."
        except Exception as exc:
            revocation_error = f"Google upstream revocation error: {exc}"

        conn.connection_status = "revoked"
        conn.credential_reference = "revoked"
        meta = _conn_meta(conn)
        meta["status_detail"] = "revoked" if revocation_error is None else "revoked_local_only"
        meta["last_error"] = revocation_error
        conn.granted_scopes = meta
        db.add(
            AuditLog(
                organization_id=conn.organization_id,
                actor_id=user.id,
                action=f"integration.{self.capabilities.provider}.disconnect",
                resource_type="integration_connection",
                resource_id=str(conn.id),
                before_state={"provider": self.capabilities.provider, "revocation_error": revocation_error},
            )
        )
        db.commit()


class GoogleCalendarProvider(_GoogleOAuthBase):
    capabilities = ProviderCapabilities(
        provider=IntegrationProvider.GOOGLE_CALENDAR.value,
        display_name="Google Calendar",
        scopes=("https://www.googleapis.com/auth/calendar.readonly",),
        supports_pkce=True,
        supports_incremental_sync=True,
        env_keys=("GOOGLE_INTEGRATION_CLIENT_ID", "GOOGLE_INTEGRATION_CLIENT_SECRET"),
    )

    def list_calendars(self, db: Session, conn: IntegrationConnection) -> list[dict[str, Any]]:
        creds = self.refresh_credentials(db, conn)
        resp = _request_with_rate_limit(
            "GET",
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            headers={"Authorization": f"Bearer {creds['access_token']}"},
            params={"maxResults": 50},
        )
        if resp.status_code != 200:
            raise ValueError(f"Google Calendar list failed ({resp.status_code}).")
        return [
            {
                "id": item.get("id"),
                "summary": item.get("summary"),
                "primary": bool(item.get("primary")),
            }
            for item in (resp.json().get("items") or [])
            if item.get("id")
        ]

    def sync_project_events(
        self,
        db: Session,
        *,
        conn: IntegrationConnection,
        project_id: int,
        user: User,
        max_results: int = 25,
    ) -> dict[str, Any]:
        project = get_project(db, project_id, user)
        creds = self.refresh_credentials(db, conn)
        meta = _conn_meta(conn)
        calendars = list(meta.get("selected_calendars") or ["primary"])
        sync_tokens = dict(meta.get("calendar_sync_tokens") or {})
        collected: list[dict[str, Any]] = []

        for cal_id in calendars[:5]:
            params: dict[str, Any] = {
                "maxResults": max(1, min(max_results, 50)),
                "singleEvents": "true",
            }
            if sync_tokens.get(cal_id):
                params["syncToken"] = sync_tokens[cal_id]
            else:
                params["timeMin"] = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()

            resp = _request_with_rate_limit(
                "GET",
                f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                params=params,
            )
            if resp.status_code == 410 and "syncToken" in params:
                params.pop("syncToken")
                params["timeMin"] = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
                resp = _request_with_rate_limit(
                    "GET",
                    f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events",
                    headers={"Authorization": f"Bearer {creds['access_token']}"},
                    params=params,
                )
            if resp.status_code != 200:
                meta["status_detail"] = "error"
                meta["last_error"] = f"Google Calendar sync failed ({resp.status_code})."
                conn.granted_scopes = meta
                db.commit()
                raise ValueError(meta["last_error"])

            data = resp.json()
            if data.get("nextSyncToken"):
                sync_tokens[cal_id] = data["nextSyncToken"]
            for ev in data.get("items") or []:
                start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date")
                end = (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date")
                collected.append(
                    {
                        "external_source_id": f"{cal_id}:{ev.get('id')}",
                        "event_type": "calendar_event",
                        "calendar_id": cal_id,
                        "title": ev.get("summary") or "Untitled Event",
                        "summary": ev.get("summary") or "Untitled Event",
                        "description": (ev.get("description") or "")[:1000],
                        "start_time": start,
                        "end_time": end,
                        "timestamp": start or ev.get("updated"),
                        "updated_at": ev.get("updated"),
                        "organizer": (ev.get("organizer") or {}).get("email"),
                        "attendees": [a.get("email") for a in (ev.get("attendees") or []) if a.get("email")][:20],
                        "meeting_link": ev.get("hangoutLink"),
                        "source_url": ev.get("htmlLink"),
                    }
                )

        run, inserted = _save_synced_events(
            db,
            organization_id=project.organization_id,
            project_id=project_id,
            user_id=user.id,
            provider=self.capabilities.provider,
            events=collected,
        )
        meta["calendar_sync_tokens"] = sync_tokens
        meta["status_detail"] = "healthy"
        meta["last_sync_at"] = datetime.now(timezone.utc).isoformat()
        meta["last_error"] = None
        conn.granted_scopes = meta
        db.commit()
        return {"run_id": run.id, "retrieved": len(collected), "inserted": inserted, "status": "healthy"}


class GmailProvider(_GoogleOAuthBase):
    capabilities = ProviderCapabilities(
        provider=IntegrationProvider.GMAIL.value,
        display_name="Gmail",
        scopes=("https://www.googleapis.com/auth/gmail.readonly",),
        supports_pkce=True,
        supports_incremental_sync=True,
        env_keys=("GOOGLE_INTEGRATION_CLIENT_ID", "GOOGLE_INTEGRATION_CLIENT_SECRET"),
    )

    def sync_project_messages(
        self,
        db: Session,
        *,
        conn: IntegrationConnection,
        project_id: int,
        user: User,
        query: str | None = None,
        max_results: int = 15,
    ) -> dict[str, Any]:
        project = get_project(db, project_id, user)
        creds = self.refresh_credentials(db, conn)
        meta = _conn_meta(conn)
        effective_query = (query or "").strip()
        if not effective_query:
            filters = meta.get("mail_query_filters") or []
            effective_query = " OR ".join(filters[:3]) if filters else f'"{project.name}"'

        list_resp = _request_with_rate_limit(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers={"Authorization": f"Bearer {creds['access_token']}"},
            params={"q": effective_query, "maxResults": max(1, min(max_results, 25))},
        )
        if list_resp.status_code != 200:
            raise ValueError(f"Gmail message search failed ({list_resp.status_code}).")

        collected: list[dict[str, Any]] = []
        for msg_ref in (list_resp.json().get("messages") or [])[:20]:
            msg_id = msg_ref.get("id")
            if not msg_id:
                continue
            detail_resp = _request_with_rate_limit(
                "GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
            )
            if detail_resp.status_code != 200:
                continue
            detail = detail_resp.json()
            headers_map = {
                h.get("name", "").lower(): h.get("value", "")
                for h in ((detail.get("payload") or {}).get("headers") or [])
            }
            snippet = detail.get("snippet") or ""
            collected.append(
                {
                    "external_source_id": msg_id,
                    "thread_id": detail.get("threadId"),
                    "event_type": "gmail_message",
                    "subject": headers_map.get("subject") or "(No Subject)",
                    "summary": f"{headers_map.get('subject') or '(No Subject)'}: {snippet[:200]}",
                    "actor": headers_map.get("from"),
                    "timestamp": headers_map.get("date") or datetime.now(timezone.utc).isoformat(),
                    "evidence": snippet[:800],
                    "query_used": effective_query,
                    "source_url": f"https://mail.google.com/mail/u/0/#inbox/{msg_id}",
                    "candidate_action_items": [],
                }
            )

        run, inserted = _save_synced_events(
            db,
            organization_id=project.organization_id,
            project_id=project_id,
            user_id=user.id,
            provider=self.capabilities.provider,
            events=collected,
        )
        meta["status_detail"] = "healthy"
        meta["last_sync_at"] = datetime.now(timezone.utc).isoformat()
        meta["last_error"] = None
        conn.granted_scopes = meta
        db.commit()
        return {"run_id": run.id, "retrieved": len(collected), "inserted": inserted, "query": effective_query}


class SlackProvider(ExternalIntegrationAdapter):
    capabilities = ProviderCapabilities(
        provider=IntegrationProvider.SLACK.value,
        display_name="Slack",
        scopes=("channels:read", "channels:history"),
        supports_pkce=False,
        supports_incremental_sync=True,
        env_keys=("SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET"),
    )

    def _client_id(self) -> str:
        return (os.getenv("SLACK_CLIENT_ID") or settings.SLACK_CLIENT_ID or "").strip()

    def _client_secret(self) -> str:
        return (os.getenv("SLACK_CLIENT_SECRET") or settings.SLACK_CLIENT_SECRET or "").strip()

    def _redirect_uri(self) -> str:
        return (
            os.getenv("SLACK_REDIRECT_URI")
            or settings.SLACK_REDIRECT_URI
            or "http://localhost:5173/integrations/slack/callback"
        ).strip()

    def build_authorize_url(self, db: Session, *, user: User, project_id: int | None = None) -> dict[str, Any]:
        if not self.is_configured():
            raise ValueError(f"Missing Slack OAuth settings: {', '.join(self.missing_env())}")
        org = ensure_personal_organization(db, user)
        if project_id is not None:
            get_project(db, project_id, user)
        state, _ = _create_oauth_state(
            db,
            user_id=user.id,
            organization_id=org.id,
            project_id=project_id,
            provider=self.capabilities.provider,
            use_pkce=False,
        )
        params = {
            "client_id": self._client_id(),
            "scope": ",".join(self.capabilities.scopes),
            "redirect_uri": self._redirect_uri(),
            "state": state,
        }
        return {
            "provider": self.capabilities.provider,
            "authorize_url": f"https://slack.com/oauth/v2/authorize?{urlencode(params)}",
            "state": state,
            "scopes": list(self.capabilities.scopes),
        }

    def exchange_code(self, db: Session, *, user: User, code: str, state: str) -> IntegrationConnection:
        if not self.is_configured():
            raise ValueError(f"Missing Slack OAuth settings: {', '.join(self.missing_env())}")
        state_row, _ = _consume_oauth_state(db, state_token=state, user_id=user.id, provider=self.capabilities.provider)
        resp = _request_with_rate_limit(
            "POST",
            "https://slack.com/api/oauth.v2.access",
            data={
                "client_id": self._client_id(),
                "client_secret": self._client_secret(),
                "code": code,
                "redirect_uri": self._redirect_uri(),
            },
        )
        data = resp.json() if resp.status_code == 200 else {}
        if not data.get("ok") or not data.get("access_token"):
            raise ValueError(f"Slack OAuth exchange failed: {data.get('error') or resp.status_code}")
        team = data.get("team") or {}
        team_id = str(team.get("id") or f"slack-{user.id}")
        creds: dict[str, Any] = {"access_token": data["access_token"], "scope": data.get("scope", "")}
        if data.get("refresh_token"):
            creds["refresh_token"] = data["refresh_token"]
        if data.get("expires_in"):
            creds["expires_at"] = (
                datetime.now(timezone.utc) + timedelta(seconds=int(data["expires_in"]))
            ).isoformat()
        meta = {
            "scopes": str(creds["scope"]).split(","),
            "status_detail": "connected",
            "project_ids": [state_row.project_id] if state_row.project_id else [],
            "selected_channels": [],
            "channel_cursors": {},
            "last_sync_at": None,
            "last_error": None,
        }
        conn = (
            db.query(IntegrationConnection)
            .filter(
                IntegrationConnection.organization_id == state_row.organization_id,
                IntegrationConnection.provider == self.capabilities.provider,
                IntegrationConnection.external_account_id == team_id,
            )
            .first()
        )
        if conn is None:
            conn = IntegrationConnection(
                organization_id=state_row.organization_id,
                connected_by=user.id,
                provider=self.capabilities.provider,
                external_account_id=team_id,
                external_account_type="slack_workspace",
                display_name=team.get("name") or team_id,
                granted_scopes=meta,
                connection_status="active",
                credential_reference=encrypt_oauth_credentials(creds),
            )
            db.add(conn)
        else:
            conn.granted_scopes = meta
            conn.connection_status = "active"
            conn.credential_reference = encrypt_oauth_credentials(creds)
        db.commit()
        db.refresh(conn)
        return conn

    def refresh_credentials(self, db: Session, conn: IntegrationConnection) -> dict[str, Any]:
        creds = decrypt_oauth_credentials(conn.credential_reference)
        exp_raw = creds.get("expires_at")
        if not exp_raw:
            return creds
        exp = datetime.fromisoformat(str(exp_raw))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp > datetime.now(timezone.utc) + timedelta(seconds=60):
            return creds
        refresh_token = creds.get("refresh_token")
        if not refresh_token:
            conn.connection_status = "expired"
            meta = _conn_meta(conn)
            meta["status_detail"] = "expired"
            conn.granted_scopes = meta
            db.commit()
            raise ValueError("Slack access token expired and no refresh token is available.")
        resp = _request_with_rate_limit(
            "POST",
            "https://slack.com/api/oauth.v2.access",
            data={
                "client_id": self._client_id(),
                "client_secret": self._client_secret(),
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        data = resp.json() if resp.status_code == 200 else {}
        if not data.get("ok") or not data.get("access_token"):
            conn.connection_status = "expired"
            meta = _conn_meta(conn)
            meta["status_detail"] = "expired"
            meta["last_error"] = f"Slack token refresh failed: {data.get('error') or resp.status_code}"
            conn.granted_scopes = meta
            db.commit()
            raise ValueError(meta["last_error"])
        creds["access_token"] = data["access_token"]
        if data.get("refresh_token"):
            creds["refresh_token"] = data["refresh_token"]
        if data.get("expires_in"):
            creds["expires_at"] = (
                datetime.now(timezone.utc) + timedelta(seconds=int(data["expires_in"]))
            ).isoformat()
        conn.credential_reference = encrypt_oauth_credentials(creds)
        conn.connection_status = "active"
        db.commit()
        return creds

    def disconnect(self, db: Session, conn: IntegrationConnection, user: User) -> None:
        revocation_error: str | None = None
        try:
            creds = decrypt_oauth_credentials(conn.credential_reference)
            token = creds.get("access_token")
            if token:
                resp = _request_with_rate_limit(
                    "POST",
                    "https://slack.com/api/auth.revoke",
                    headers={"Authorization": f"Bearer {token}"},
                )
                data = resp.json() if resp.status_code == 200 else {}
                if resp.status_code != 200 or not data.get("ok"):
                    revocation_error = f"Slack auth.revoke failed: {data.get('error') or resp.status_code}"
        except Exception as exc:
            revocation_error = f"Slack upstream revocation error: {exc}"

        conn.connection_status = "revoked"
        conn.credential_reference = "revoked"
        meta = _conn_meta(conn)
        meta["status_detail"] = "revoked" if revocation_error is None else "revoked_local_only"
        meta["last_error"] = revocation_error
        conn.granted_scopes = meta
        db.add(
            AuditLog(
                organization_id=conn.organization_id,
                actor_id=user.id,
                action=f"integration.{self.capabilities.provider}.disconnect",
                resource_type="integration_connection",
                resource_id=str(conn.id),
                before_state={"provider": self.capabilities.provider, "revocation_error": revocation_error},
            )
        )
        db.commit()

    def list_channels(self, db: Session, conn: IntegrationConnection) -> list[dict[str, Any]]:
        creds = self.refresh_credentials(db, conn)
        resp = _request_with_rate_limit(
            "GET",
            "https://slack.com/api/conversations.list",
            headers={"Authorization": f"Bearer {creds['access_token']}"},
            params={"types": "public_channel", "exclude_archived": "true", "limit": 50},
        )
        data = resp.json() if resp.status_code == 200 else {}
        if not data.get("ok"):
            raise ValueError(f"Slack channel list failed: {data.get('error') or resp.status_code}")
        return [{"id": c.get("id"), "name": c.get("name")} for c in (data.get("channels") or []) if c.get("id")]

    def sync_project_channels(
        self,
        db: Session,
        *,
        conn: IntegrationConnection,
        project_id: int,
        user: User,
        limit_per_channel: int = 25,
    ) -> dict[str, Any]:
        project = get_project(db, project_id, user)
        creds = self.refresh_credentials(db, conn)
        meta = _conn_meta(conn)
        channels = list(meta.get("selected_channels") or [])
        if not channels:
            raise ValueError("Select at least one Slack channel before synchronizing.")
        cursors = dict(meta.get("channel_cursors") or {})
        collected: list[dict[str, Any]] = []

        for ch_id in channels[:5]:
            params: dict[str, Any] = {"channel": ch_id, "limit": max(1, min(limit_per_channel, 50))}
            if cursors.get(ch_id):
                params["oldest"] = cursors[ch_id]
            resp = _request_with_rate_limit(
                "GET",
                "https://slack.com/api/conversations.history",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                params=params,
            )
            data = resp.json() if resp.status_code == 200 else {}
            if not data.get("ok"):
                raise ValueError(f"Slack channel history failed: {data.get('error') or resp.status_code}")
            msgs = data.get("messages") or []
            if msgs:
                latest_ts = max(str(m.get("ts") or "0") for m in msgs)
                cursors[ch_id] = latest_ts
            for m in msgs:
                ts = str(m.get("ts") or "")
                text_val = str(m.get("text") or "")
                collected.append(
                    {
                        "external_source_id": f"{ch_id}:{ts}",
                        "channel_id": ch_id,
                        "event_type": "slack_message",
                        "summary": text_val[:220],
                        "evidence": text_val[:800],
                        "actor": m.get("user"),
                        "timestamp": datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat() if ts else None,
                    }
                )

        run, inserted = _save_synced_events(
            db,
            organization_id=project.organization_id,
            project_id=project_id,
            user_id=user.id,
            provider=self.capabilities.provider,
            events=collected,
        )
        meta["channel_cursors"] = cursors
        meta["status_detail"] = "healthy"
        meta["last_sync_at"] = datetime.now(timezone.utc).isoformat()
        meta["last_error"] = None
        conn.granted_scopes = meta
        db.commit()
        return {"run_id": run.id, "retrieved": len(collected), "inserted": inserted, "status": "healthy"}


class MicrosoftGraphFoundation:
    """Common Microsoft Graph OAuth & read-only API foundation for Outlook and Teams."""

    OUTLOOK_SCOPES = ("offline_access", "Mail.Read", "Calendars.Read")
    TEAMS_SCOPES = ("offline_access", "ChannelMessage.Read.All")

    @staticmethod
    def is_configured() -> bool:
        return bool(
            (os.getenv("MICROSOFT_CLIENT_ID") or settings.MICROSOFT_CLIENT_ID)
            and (os.getenv("MICROSOFT_CLIENT_SECRET") or settings.MICROSOFT_CLIENT_SECRET)
        )

    @staticmethod
    def missing_env() -> list[str]:
        missing = []
        if not (os.getenv("MICROSOFT_CLIENT_ID") or settings.MICROSOFT_CLIENT_ID):
            missing.append("MICROSOFT_CLIENT_ID")
        if not (os.getenv("MICROSOFT_CLIENT_SECRET") or settings.MICROSOFT_CLIENT_SECRET):
            missing.append("MICROSOFT_CLIENT_SECRET")
        return missing

    @staticmethod
    def status_summary() -> dict[str, Any]:
        configured = MicrosoftGraphFoundation.is_configured()
        return {
            "configured": configured,
            "missing_env": MicrosoftGraphFoundation.missing_env(),
            "outlook_scopes": list(MicrosoftGraphFoundation.OUTLOOK_SCOPES),
            "teams_scopes": list(MicrosoftGraphFoundation.TEAMS_SCOPES),
            "status": "oauth_setup_required" if configured else "not_configured",
        }


PROVIDERS: dict[str, ExternalIntegrationAdapter] = {
    IntegrationProvider.GOOGLE_CALENDAR.value: GoogleCalendarProvider(),
    IntegrationProvider.GMAIL.value: GmailProvider(),
    IntegrationProvider.SLACK.value: SlackProvider(),
}


def get_unified_project_timeline(
    db: Session,
    *,
    project_id: int,
    user: User,
    provider: str | None = None,
    event_type: str | None = None,
    actor: str | None = None,
    limit: int = 40,
) -> dict[str, Any]:
    """
    Build a normalized, source-backed engineering activity timeline for an
    authorized project without duplicating source tables.
    """
    project = get_project(db, project_id, user)
    items: list[dict[str, Any]] = []

    # 1. Project tasks & approvals (facts)
    if provider in (None, "pagetrail"):
        tasks = (
            db.query(Task)
            .filter(Task.project_id == project.id)
            .order_by(Task.updated_at.desc())
            .limit(15)
            .all()
        )
        for t in tasks:
            items.append(
                {
                    "event_type": "project_task",
                    "project_id": project.id,
                    "provider": "pagetrail",
                    "external_source_id": f"task:{t.id}",
                    "actor": str(t.assignee_id or t.created_by),
                    "timestamp": t.updated_at.isoformat() if t.updated_at else None,
                    "summary": f"Task [{t.status.value}] {t.title}",
                    "evidence": (t.description or "")[:300],
                    "is_interpretation": False,
                }
            )
        approvals = (
            db.query(AgentApproval)
            .join(AgentRun, AgentApproval.agent_run_id == AgentRun.id)
            .filter(AgentRun.project_id == project.id)
            .order_by(AgentApproval.requested_at.desc())
            .limit(10)
            .all()
        )
        for ap in approvals:
            items.append(
                {
                    "event_type": "agent_approval",
                    "project_id": project.id,
                    "provider": "pagetrail",
                    "external_source_id": f"approval:{ap.id}",
                    "actor": str(ap.approver_id or ap.requested_by),
                    "timestamp": (ap.decided_at or ap.requested_at).isoformat() if (ap.decided_at or ap.requested_at) else None,
                    "summary": f"Operation {ap.action_type} ({ap.status.value})",
                    "evidence": ap.decision_note or "",
                    "is_interpretation": False,
                }
            )
        notes = (
            db.query(MeetingNote)
            .filter(MeetingNote.project_id == project.id)
            .order_by(MeetingNote.meeting_date.desc())
            .limit(10)
            .all()
        )
        for n in notes:
            items.append(
                {
                    "event_type": "meeting_note",
                    "project_id": project.id,
                    "provider": "pagetrail",
                    "external_source_id": f"meeting_note:{n.id}",
                    "actor": str(n.created_by),
                    "timestamp": n.meeting_date.isoformat() if n.meeting_date else None,
                    "summary": f"Meeting Note: {n.title}",
                    "evidence": (n.summary or n.raw_content or "")[:300],
                    "is_interpretation": bool(n.summary),
                }
            )

    # 2. GitHub synced activity
    if provider in (None, "github"):
        repo_links = (
            db.query(IntegrationRepository)
            .filter(IntegrationRepository.project_id == project.id, IntegrationRepository.is_active.is_(True))
            .all()
        )
        repo_ids = [r.github_repository_id for r in repo_links]
        if repo_ids:
            for c in (
                db.query(GitHubCommit)
                .filter(GitHubCommit.github_repository_id.in_(repo_ids))
                .order_by(GitHubCommit.committed_at.desc())
                .limit(10)
                .all()
            ):
                items.append(
                    {
                        "event_type": "github_commit",
                        "project_id": project.id,
                        "provider": "github",
                        "external_source_id": c.sha,
                        "actor": c.author_name,
                        "timestamp": c.committed_at.isoformat() if c.committed_at else None,
                        "source_url": c.html_url,
                        "summary": f"Commit {c.sha[:7]}: {(c.message or '').splitlines()[0][:160]}",
                        "evidence": c.message[:300] if c.message else "",
                        "is_interpretation": False,
                    }
                )
            for pr in (
                db.query(GitHubPullRequest)
                .filter(GitHubPullRequest.github_repository_id.in_(repo_ids))
                .order_by(GitHubPullRequest.updated_at_github.desc())
                .limit(10)
                .all()
            ):
                items.append(
                    {
                        "event_type": "github_pull_request",
                        "project_id": project.id,
                        "provider": "github",
                        "external_source_id": f"pr:{pr.pr_number}",
                        "actor": pr.author_login,
                        "timestamp": pr.updated_at_github.isoformat() if pr.updated_at_github else None,
                        "source_url": pr.html_url,
                        "summary": f"PR #{pr.pr_number} [{pr.state}]: {pr.title}",
                        "evidence": (pr.body or "")[:300],
                        "is_interpretation": False,
                    }
                )
            for iss in (
                db.query(GitHubIssue)
                .filter(GitHubIssue.github_repository_id.in_(repo_ids))
                .order_by(GitHubIssue.updated_at_github.desc())
                .limit(10)
                .all()
            ):
                items.append(
                    {
                        "event_type": "github_issue",
                        "project_id": project.id,
                        "provider": "github",
                        "external_source_id": f"issue:{iss.issue_number}",
                        "actor": iss.author_login,
                        "timestamp": iss.updated_at_github.isoformat() if iss.updated_at_github else None,
                        "source_url": iss.html_url,
                        "summary": f"Issue #{iss.issue_number} [{iss.state}]: {iss.title}",
                        "evidence": (iss.body or "")[:300],
                        "is_interpretation": False,
                    }
                )

    # 3. External synced signals stored in AgentEvent (Google Calendar, Gmail, Slack)
    ext_events = (
        db.query(AgentEvent)
        .join(AgentRun, AgentEvent.agent_run_id == AgentRun.id)
        .filter(
            AgentRun.organization_id == project.organization_id,
            AgentRun.project_id == project.id,
            AgentEvent.event_type.like("external.%"),
        )
        .order_by(AgentEvent.created_at.desc())
        .limit(50)
        .all()
    )
    for row in ext_events:
        payload = row.event_payload if isinstance(row.event_payload, dict) else {}
        ev_provider = str(payload.get("provider") or row.event_type.replace("external.", ""))
        if provider and ev_provider != provider:
            continue
        items.append(
            {
                "event_type": payload.get("event_type") or ev_provider,
                "project_id": project.id,
                "provider": ev_provider,
                "external_source_id": payload.get("external_source_id") or str(row.id),
                "actor": payload.get("actor") or payload.get("organizer"),
                "timestamp": payload.get("timestamp") or row.created_at.isoformat(),
                "source_url": payload.get("source_url"),
                "summary": payload.get("summary") or payload.get("title") or "",
                "evidence": payload.get("evidence") or payload.get("description") or "",
                "synced_at": payload.get("synced_at") or row.created_at.isoformat(),
                "is_interpretation": False,
            }
        )

    if event_type:
        items = [i for i in items if i.get("event_type") == event_type]
    if actor:
        needle = actor.lower()
        items = [i for i in items if needle in str(i.get("actor") or "").lower()]

    items.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
    return {
        "project_id": project.id,
        "project_name": project.name,
        "count": min(len(items), max(1, min(limit, 100))),
        "events": items[: max(1, min(limit, 100))],
    }

