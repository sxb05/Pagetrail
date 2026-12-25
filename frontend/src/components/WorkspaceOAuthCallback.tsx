import { useEffect, useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, CircleAlert, Link2 } from "lucide-react";
import brandLogoUrl from "../assets/pagetrail-icon.png";
import { queryClient } from "../queryClient";
import { queryKeys } from "../queryKeys";

type Props = {
  channel: "google" | "slack";
  authenticatedFetch: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  navigate: (path: string) => void;
  sessionId: string;
};

type PendingOAuth = {
  provider: string;
  state: string;
  projectId: number | null;
};

type CachedOutcome =
  | { kind: "success"; target: string; provider: string }
  | { kind: "error"; message: string; target: string };

const PENDING_PREFIX = "pagetrail_oauth_pending:";
const PENDING_LATEST_KEY = "pagetrail_oauth_pending_latest";
const DONE_PREFIX = "pagetrail_oauth_done:";

export function savePendingOAuthState(pending: PendingOAuth): void {
  try {
    const serialized = JSON.stringify(pending);
    sessionStorage.setItem(`${PENDING_PREFIX}${pending.state}`, serialized);
    sessionStorage.setItem(PENDING_LATEST_KEY, serialized);
  } catch {
    // Ignore storage errors in restricted environments.
  }
}

function readPendingOAuthState(state: string): PendingOAuth | null {
  try {
    const raw =
      (state ? sessionStorage.getItem(`${PENDING_PREFIX}${state}`) : null) ||
      sessionStorage.getItem(PENDING_LATEST_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as PendingOAuth;
  } catch {
    return null;
  }
}

function clearPendingOAuthState(state: string): void {
  try {
    if (state) sessionStorage.removeItem(`${PENDING_PREFIX}${state}`);
    sessionStorage.removeItem(PENDING_LATEST_KEY);
  } catch {
    // Ignore storage errors.
  }
}

function readDoneOutcome(state: string): CachedOutcome | null {
  try {
    const raw = sessionStorage.getItem(`${DONE_PREFIX}${state}`);
    return raw ? (JSON.parse(raw) as CachedOutcome) : null;
  } catch {
    return null;
  }
}

function writeDoneOutcome(state: string, outcome: CachedOutcome): void {
  try {
    sessionStorage.setItem(`${DONE_PREFIX}${state}`, JSON.stringify(outcome));
  } catch {
    // Ignore storage errors.
  }
}

export default function WorkspaceOAuthCallback({
  channel,
  authenticatedFetch,
  navigate,
  sessionId,
}: Props) {
  const [statusMessage, setStatusMessage] = useState(
    `Completing ${channel === "google" ? "Google" : "Slack"} authorization...`,
  );
  const [error, setError] = useState("");
  const [returnTarget, setReturnTarget] = useState("/projects");
  const startedStateRef = useRef<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const state = params.get("state")?.trim() || "";
    const code = params.get("code")?.trim() || "";
    const oauthError = params.get("error")?.trim() || "";
    const oauthErrorDesc = params.get("error_description")?.trim() || "";

    const pending = readPendingOAuthState(state);
    const fallbackTarget = pending?.projectId
      ? `/projects/${pending.projectId}?tab=integrations`
      : "/projects";
    setReturnTarget(fallbackTarget);

    if (oauthError) {
      clearPendingOAuthState(state);
      const detail = oauthErrorDesc ? `${oauthError}: ${oauthErrorDesc}` : oauthError;
      setError(`Authorization was cancelled or denied (${detail}).`);
      return;
    }

    if (!state || !code) {
      clearPendingOAuthState(state);
      setError("Missing OAuth authorization code or state parameter.");
      return;
    }

    const cached = readDoneOutcome(state);
    if (cached) {
      if (cached.kind === "success") {
        setStatusMessage(`Connected ${cached.provider}. Redirecting...`);
        navigate(cached.target);
      } else {
        setError(cached.message);
        setReturnTarget(cached.target);
      }
      return;
    }

    if (!pending || pending.state !== state) {
      clearPendingOAuthState(state);
      setError("OAuth state verification failed. Please restart the connection from Integrations.");
      return;
    }

    const provider = pending.provider || (channel === "slack" ? "slack" : "google_calendar");
    if (channel === "slack" && provider !== "slack") {
      clearPendingOAuthState(state);
      setError("OAuth callback channel mismatch for Slack.");
      return;
    }
    if (channel === "google" && !["google_calendar", "gmail"].includes(provider)) {
      clearPendingOAuthState(state);
      setError("OAuth callback channel mismatch for Google.");
      return;
    }

    if (startedStateRef.current === state) {
      return;
    }
    startedStateRef.current = state;

    const exchange = async () => {
      try {
        const res = await authenticatedFetch(`/api/integrations/${provider}/oauth/callback`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code, state }),
        });
        const data = (await res.json().catch(() => ({}))) as {
          detail?: string;
          provider?: string;
          project_ids?: number[];
        };
        if (!res.ok) {
          throw new Error(data.detail || "Unable to complete OAuth connection.");
        }
        const resolvedProjectId =
          pending.projectId ??
          (Array.isArray(data.project_ids) && data.project_ids.length > 0 ? data.project_ids[0] : null);
        const target = resolvedProjectId
          ? `/projects/${resolvedProjectId}?tab=integrations`
          : "/projects";

        clearPendingOAuthState(state);
        writeDoneOutcome(state, { kind: "success", target, provider });
        await queryClient.invalidateQueries({ queryKey: queryKeys.projectList(sessionId) });
        setStatusMessage(`Connected ${provider}. Redirecting to Integrations...`);
        navigate(target);
      } catch (err) {
        const message = err instanceof Error ? err.message : "OAuth connection failed.";
        clearPendingOAuthState(state);
        writeDoneOutcome(state, { kind: "error", message, target: fallbackTarget });
        setError(message);
      }
    };

    void exchange();
  }, [authenticatedFetch, channel, navigate, sessionId]);

  return (
    <main className="github-setup-page">
      <section className="github-setup-card" aria-live="polite">
        <div className="github-setup-brand">
          <img src={brandLogoUrl} width={22} height={22} alt="" aria-hidden="true" />
          <span>Pagetrail</span>
        </div>
        {error ? (
          <>
            <div className="github-setup-icon github-setup-icon--error">
              <CircleAlert size={22} />
            </div>
            <h1>Integration connection failed</h1>
            <p className="github-setup-error">{error}</p>
            <button
              type="button"
              className="github-setup-button"
              onClick={() => navigate(returnTarget)}
            >
              <ArrowLeft size={16} /> Back to Integrations
            </button>
          </>
        ) : (
          <>
            <div className="github-setup-icon">
              {statusMessage.startsWith("Connected") ? <CheckCircle2 size={22} /> : <Link2 size={22} />}
            </div>
            <h1>{channel === "google" ? "Connecting Google" : "Connecting Slack"}</h1>
            <p>{statusMessage}</p>
          </>
        )}
      </section>
    </main>
  );
}

