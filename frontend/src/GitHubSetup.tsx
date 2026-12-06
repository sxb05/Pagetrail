import { useEffect, useRef, useState } from "react";
import { ArrowLeft, CircleAlert, Link2 } from "lucide-react";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import { queryClient } from "./queryClient";
import { queryKeys } from "./queryKeys";

type CallbackPayload = {
  status?: string;
  detail?: string;
  organization_id?: number;
  project_id?: number | null;
};

type CachedSetupOutcome =
  | { kind: "redirect"; target: string }
  | { kind: "error"; message: string };

type Props = {
  authenticatedFetch: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  navigate: (path: string) => void;
  sessionId: string;
};

const CACHE_PREFIX = "pagetrail_github_setup:";

function readCachedOutcome(state: string): CachedSetupOutcome | null {
  try {
    const raw = sessionStorage.getItem(`${CACHE_PREFIX}${state}`);
    if (!raw) return null;
    return JSON.parse(raw) as CachedSetupOutcome;
  } catch {
    return null;
  }
}

function writeCachedOutcome(state: string, outcome: CachedSetupOutcome): void {
  try {
    sessionStorage.setItem(`${CACHE_PREFIX}${state}`, JSON.stringify(outcome));
  } catch {
    // Ignore storage quota or private-mode errors.
  }
}

export default function GitHubSetup({ authenticatedFetch, navigate, sessionId }: Props) {
  const [error, setError] = useState("");
  const startedStateRef = useRef<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const state = params.get("state")?.trim() || "";
    const rawInstallationId = params.get("installation_id")?.trim() || "";
    const setupAction = params.get("setup_action")?.trim() || null;

    if (!state) {
      setError("Missing GitHub installation state. Please restart the connection from your project's Integrations tab.");
      return;
    }

    const cached = readCachedOutcome(state);
    if (cached) {
      if (cached.kind === "redirect") {
        navigate(cached.target);
      } else {
        setError(cached.message);
      }
      return;
    }

    if (startedStateRef.current === state) {
      return;
    }
    startedStateRef.current = state;

    const parsedInstallationId =
      rawInstallationId && /^\d+$/.test(rawInstallationId) && Number(rawInstallationId) > 0
        ? Number(rawInstallationId)
        : null;

    const processCallback = async () => {
      try {
        const response = await authenticatedFetch("/api/integrations/github/callback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            state,
            installation_id: parsedInstallationId,
            setup_action: setupAction,
          }),
        });

        const data = (await response.json().catch(() => ({}))) as CallbackPayload;
        if (!response.ok) {
          const message = data.detail || "Unable to complete GitHub App installation.";
          writeCachedOutcome(state, { kind: "error", message });
          setError(message);
          return;
        }

        if (data.organization_id) {
          const invalidations = [
            queryClient.invalidateQueries({
              queryKey: queryKeys.githubOrganizationConnections(
                sessionId,
                data.organization_id,
              ),
            }),
          ];
          if (data.project_id) {
            invalidations.push(
              queryClient.invalidateQueries({
                queryKey: queryKeys.githubProjectRepositories(sessionId, data.project_id),
              }),
            );
          }
          await Promise.all(invalidations);
        }

        const outcomeStatus = data.status === "cancelled" ? "cancelled" : "connected";
        const target = data.project_id
          ? `/projects/${data.project_id}?tab=integrations&github=${outcomeStatus}`
          : `/projects?tab=integrations&github=${outcomeStatus}`;

        writeCachedOutcome(state, { kind: "redirect", target });
        navigate(target);
      } catch {
        const message = "Network error while verifying GitHub App installation. Please try again.";
        setError(message);
      }
    };

    void processCallback();
  }, [authenticatedFetch, navigate, sessionId]);

  return (
    <main className="login-page">
      <section className="login-card" aria-live="polite">
        <div className="login-brand">
          <span className="brand-mark">
            <img className="brand-logo-image" src={brandLogoUrl} width={18} height={18} alt="" />
          </span>
          <span>Pagetrail</span>
        </div>

        {error ? (
          <div style={{ marginTop: "24px" }}>
            <div className="operations-error" role="alert" style={{ display: "flex", gap: "10px", alignItems: "flex-start", padding: "12px", borderRadius: "10px" }}>
              <CircleAlert size={18} style={{ flexShrink: 0, marginTop: "2px" }} />
              <span>{error}</span>
            </div>
            <button
              className="login-button"
              type="button"
              style={{ marginTop: "18px" }}
              onClick={() => navigate("/projects")}
            >
              <ArrowLeft size={16} />
              <span>Back to Projects</span>
            </button>
          </div>
        ) : (
          <div style={{ marginTop: "24px", textAlign: "center" }}>
            <div style={{ display: "inline-flex", alignItems: "center", gap: "8px", color: "#ff9d5d", fontWeight: 600 }}>
              <Link2 size={18} />
              <span>Connecting GitHub installation…</span>
            </div>
            <p className="login-note" style={{ marginTop: "10px" }}>
              Verifying installation permissions and returning you to your project workspace.
            </p>
          </div>
        )}
      </section>
    </main>
  );
}

