import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCw, Unplug, Play, ShieldCheck, Activity, Clock } from "lucide-react";
import { fetchJson } from "../apiQuery";
import { queryClient, queryTimes } from "../queryClient";
import { queryKeys } from "../queryKeys";
import { savePendingOAuthState } from "./WorkspaceOAuthCallback";
import { PagetrailCountUp, PagetrailSpotlightCard } from "./PagetrailSurfacePrimitives";

const PROVIDER_DESCRIPTIONS: Record<string, string> = {
  google_calendar: "Read-only calendar events and meeting context.",
  gmail: "Read-only email threads matching your selected filters.",
  slack: "Read-only channel activity from selected workspace channels.",
  microsoft_outlook: "Read-only Outlook mail and calendar synchronization.",
  microsoft_teams: "Read-only Teams channel messages and activity.",
};

function formatProviderStatus(p: WorkspaceProviderItem): { label: string; tone: string } {
  if (p.last_error) return { label: "Attention needed", tone: "pt-status-pill--error" };
  if (p.connection_status === "active") return { label: "Connected", tone: "pt-status-pill--connected" };
  if (!p.credentials_configured) return { label: "Unavailable", tone: "pt-status-pill--warning" };
  return { label: "Not connected", tone: "pt-status-pill--neutral" };
}

type AuthenticatedFetch = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

type WorkspaceProviderItem = {
  provider: string;
  display_name: string;
  access_mode: string;
  required_scopes: string[];
  credentials_configured: boolean;
  missing_env: string[];
  implemented_sync: boolean;
  connection_status: string;
  status_detail: string;
  external_account_name: string | null;
  selected_calendars: string[];
  selected_channels: string[];
  mail_query_filters: string[];
  last_sync_at: string | null;
  last_error: string | null;
};

type TimelineEvent = {
  event_type: string;
  provider: string;
  external_source_id: string;
  actor: string | null;
  timestamp: string | null;
  source_url?: string | null;
  summary: string;
  evidence: string;
  is_interpretation: boolean;
};

type EvaluationReport = {
  dataset_version: string;
  evaluation_category?: string;
  provider_policy?: string;
  model_identifiers?: string[];
  run_id?: number;
  executed_at: string;
  duration_ms: number;
  rag: { hit_rate: number; context_precision: number; context_recall: number; mrr: number; cross_project_isolation_rate: number };
  tool_calling: { tool_selection_accuracy: number; retrieval_plan_accuracy: number; forbidden_tool_avoidance: number };
  workflows: { total_workflows: number; verified_workflows: number; completion_rate: number };
  security: { precision: number; recall: number; f1: number; deterministic_redaction_passed: boolean };
  providers: { classification_accuracy: number };
  latency: { sample_count: number; p50_total_ms: number | null; p95_total_ms: number | null };
  regression_warnings: string[];
};

export function WorkspaceProvidersAndTimeline({
  projectId,
  sessionId = "default",
  authenticatedFetch,
}: {
  projectId: number;
  sessionId?: string;
  authenticatedFetch: AuthenticatedFetch;
}) {
  const [providerFilter, setProviderFilter] = useState<string>("");
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [busyProvider, setBusyProvider] = useState<string | null>(null);
  const [scopeInputs, setScopeInputs] = useState<Record<string, string>>({});

  const providersQuery = useQuery({
    queryKey: queryKeys.workspaceProviders(sessionId),
    queryFn: ({ signal }) =>
      fetchJson<{ providers?: WorkspaceProviderItem[] }>(
        authenticatedFetch,
        "/api/integrations/providers",
        signal,
        "Unable to load workspace integrations.",
      ),
    staleTime: queryTimes.workspaceProviders,
  });

  const timelineQuery = useQuery({
    queryKey: queryKeys.projectTimeline(sessionId, projectId, providerFilter),
    queryFn: ({ signal }) =>
      fetchJson<{ events?: TimelineEvent[] }>(
        authenticatedFetch,
        `/api/projects/${projectId}/timeline${providerFilter ? `?provider=${encodeURIComponent(providerFilter)}` : ""}`,
        signal,
        "Unable to load workspace timeline.",
      ),
    staleTime: queryTimes.projectTimeline,
  });

  const providers = (providersQuery.data?.providers ?? []).filter((p) => p.provider !== "github");
  const timeline = timelineQuery.data?.events ?? [];

  const loadData = async () => {
    setErrorMsg("");
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.workspaceProviders(sessionId) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.projectTimelinePrefix(sessionId, projectId) }),
    ]);
  };

  const syncMutation = useMutation({
    mutationFn: async (provider: string) => {
      const res = await authenticatedFetch(`/api/integrations/${provider}/sync`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, max_results: 20 }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Sync failed for ${provider}.`);
      return { provider, data };
    },
    onSuccess: async ({ provider, data }) => {
      setStatusMsg(`Synced ${data.retrieved ?? 0} items (${data.inserted ?? 0} new) from ${provider}.`);
      await loadData();
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : "Sync failed.");
    },
  });

  const saveScopeMutation = useMutation({
    mutationFn: async (provider: string) => {
      const raw = (scopeInputs[provider] ?? "").split(",").map((v) => v.trim()).filter(Boolean);
      const body =
        provider === "google_calendar"
          ? { selected_calendars: raw }
          : provider === "slack"
            ? { selected_channels: raw }
            : { mail_query_filters: raw };
      const res = await authenticatedFetch(`/api/integrations/${provider}/scope`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || "Unable to update scope.");
      }
      return provider;
    },
    onSuccess: async (provider) => {
      setStatusMsg(`Updated ${provider} scope filter.`);
      await queryClient.invalidateQueries({ queryKey: queryKeys.workspaceProviders(sessionId) });
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : "Unable to update scope.");
    },
  });

  const disconnectMutation = useMutation({
    mutationFn: async (provider: string) => {
      const res = await authenticatedFetch(`/api/integrations/providers/${provider}`, { method: "DELETE" });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || "Unable to disconnect provider.");
      }
      return provider;
    },
    onSuccess: async (provider) => {
      setStatusMsg(`Disconnected ${provider}.`);
      await loadData();
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : "Unable to disconnect provider.");
    },
  });

  const startOAuth = async (provider: string) => {
    setBusyProvider(provider);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await authenticatedFetch(`/api/integrations/${provider}/oauth/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to start OAuth authorization.");
      if (data.authorize_url && data.state) {
        savePendingOAuthState({ provider, state: data.state, projectId });
        setStatusMsg(`Redirecting to ${provider} for authorization...`);
        window.location.assign(data.authorize_url);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "OAuth start failed.");
    } finally {
      setBusyProvider(null);
    }
  };

  const syncProvider = async (provider: string) => {
    setBusyProvider(provider);
    setErrorMsg("");
    setStatusMsg("");
    try {
      await syncMutation.mutateAsync(provider);
    } finally {
      setBusyProvider(null);
    }
  };

  const saveScope = async (provider: string) => {
    setErrorMsg("");
    setStatusMsg("");
    await saveScopeMutation.mutateAsync(provider);
  };

  const disconnect = async (provider: string) => {
    setErrorMsg("");
    setStatusMsg("");
    await disconnectMutation.mutateAsync(provider);
  };

  return (
    <div style={{ marginTop: "1.5rem", display: "grid", gap: "1rem" }}>
      <section className="operations-panel">
        <div className="operations-panel-header">
          <h2>Connected Workspace Providers (Read-Only)</h2>
          <button type="button" onClick={() => void loadData()}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        {statusMsg && <div className="integrations-banner integrations-banner--success">{statusMsg}</div>}
        {errorMsg && <div className="operations-error integrations-banner">{errorMsg}</div>}
        <div className="pt-provider-grid">
          {providers.map((p) => {
            const isConnected = p.connection_status === "active";
            const status = formatProviderStatus(p);
            const description = PROVIDER_DESCRIPTIONS[p.provider] || "Read-only workspace integration.";
            return (
              <PagetrailSpotlightCard key={p.provider} className="pt-provider-card">
                <div>
                  <div className="pt-provider-card__head">
                    <h3 className="pt-provider-card__title">{p.display_name}</h3>
                    <span className={`pt-status-pill ${status.tone}`}>{status.label}</span>
                  </div>
                  <div className="pt-provider-card__meta">
                    {description}
                    {p.external_account_name ? ` · Account: ${p.external_account_name}` : ""}
                    {p.last_sync_at ? ` · Last synced ${new Date(p.last_sync_at).toLocaleString()}` : ""}
                  </div>
                  {isConnected && (
                    <div className="pt-provider-scope-row">
                      <input
                        className="pt-input"
                        type="text"
                        placeholder={
                          p.provider === "google_calendar"
                            ? "Calendars (e.g. primary)"
                            : p.provider === "slack"
                              ? "Channel IDs (e.g. C01ENG)"
                              : "Mail filter query"
                        }
                        value={scopeInputs[p.provider] ?? ""}
                        onChange={(e) => setScopeInputs((prev) => ({ ...prev, [p.provider]: e.target.value }))}
                      />
                      <button type="button" className="pt-btn" onClick={() => void saveScope(p.provider)}>
                        Save
                      </button>
                    </div>
                  )}
                </div>
                <div className="pt-provider-actions">
                  {p.credentials_configured && p.implemented_sync && !isConnected && (
                    <button type="button" className="operations-primary" disabled={busyProvider === p.provider} onClick={() => void startOAuth(p.provider)}>
                      Connect
                    </button>
                  )}
                  {isConnected && (
                    <>
                      <button type="button" className="pt-btn" disabled={busyProvider === p.provider} onClick={() => void syncProvider(p.provider)}>
                        <RefreshCw size={13} /> Sync now
                      </button>
                      <button type="button" className="pt-btn pt-btn--ghost" onClick={() => void disconnect(p.provider)}>
                        <Unplug size={13} /> Disconnect
                      </button>
                    </>
                  )}
                </div>
              </PagetrailSpotlightCard>
            );
          })}
        </div>
      </section>

      <section className="operations-panel">
        <div className="operations-panel-header">
          <h2>Unified Engineering Activity Timeline</h2>
          <select value={providerFilter} onChange={(e) => setProviderFilter(e.target.value)}>
            <option value="">All providers</option>
            <option value="pagetrail">Pagetrail</option>
            <option value="github">GitHub</option>
            <option value="google_calendar">Google Calendar</option>
            <option value="gmail">Gmail</option>
            <option value="slack">Slack</option>
          </select>
        </div>
        {timeline.length === 0 ? (
          <p className="operations-empty">No source-backed timeline events recorded yet.</p>
        ) : (
          <div className="task-table">
            {timeline.map((ev) => (
              <div key={`${ev.provider}-${ev.external_source_id}`} className="task-table-row">
                <div>
                  <strong>[{ev.provider}] {ev.summary}</strong>
                  <small style={{ display: "block", opacity: 0.78 }}>
                    <Clock size={12} style={{ verticalAlign: "middle" }} /> {ev.timestamp || "Unknown time"}
                    {ev.actor ? ` · Actor: ${ev.actor}` : ""} · {ev.is_interpretation ? "AI summary" : "Source fact"}
                  </small>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export function EvaluationDashboardPanel({
  sessionId = "default",
  authenticatedFetch,
}: {
  sessionId?: string;
  authenticatedFetch: AuthenticatedFetch;
}) {
  const historyQuery = useQuery({
    queryKey: queryKeys.evaluationHistory(sessionId),
    queryFn: ({ signal }) =>
      fetchJson<{ latest?: EvaluationReport | null; items?: EvaluationReport[] }>(
        authenticatedFetch,
        "/api/evaluations/history",
        signal,
        "Unable to load evaluation history.",
      ),
    staleTime: queryTimes.evaluationHistory,
  });

      const runSuiteMutation = useMutation({
        mutationFn: async () => {
          const res = await authenticatedFetch("/api/evaluations/run", { method: "POST" });
          if (!res.ok) {
            const d = await res.json().catch(() => ({}));
            throw new Error(d.detail || "Evaluation run failed.");
          }
          return (await res.json()) as EvaluationReport;
        },
        onSuccess: async () => {
          await queryClient.invalidateQueries({ queryKey: queryKeys.evaluationHistory(sessionId) });
      },
  });

    const latest = historyQuery.data?.latest ?? null;
    const history = historyQuery.data?.items ?? [];
    const running = runSuiteMutation.isPending;
    const error =
      (runSuiteMutation.error instanceof Error ? runSuiteMutation.error.message : "") ||
      (historyQuery.error instanceof Error ? historyQuery.error.message : "");

    const runSuite = async () => {
      await runSuiteMutation.mutateAsync();
    };

    return (
      <section className="operations-panel">
        <div className="operations-panel-header">
          <h2>Agent Evaluation & Reliability Dashboard</h2>
          <button type="button" className="operations-primary" disabled={running} onClick={() => void runSuite()}>
            <Play size={14} /> {running ? "Running..." : "Run Evaluation Suite"}
          </button>
        </div>
        {error && <div className="operations-error">{error}</div>}
        {latest ? (
          <div className="pt-eval-grid" style={{ marginTop: "0.75rem" }}>
            <PagetrailSpotlightCard className="pt-eval-tile">
              <span className="pt-eval-tile__label"><Activity size={13} style={{ verticalAlign: "middle" }} /> RAG Hit Rate</span>
              <strong className="pt-eval-tile__value"><PagetrailCountUp to={Math.round(latest.rag.hit_rate * 100)} suffix="%" /></strong>
              <span className="pt-eval-tile__sub">Precision: {Math.round(latest.rag.context_precision * 100)}%</span>
            </PagetrailSpotlightCard>
            <PagetrailSpotlightCard className="pt-eval-tile">
              <span className="pt-eval-tile__label"><ShieldCheck size={13} style={{ verticalAlign: "middle" }} /> Security Precision</span>
              <strong className="pt-eval-tile__value"><PagetrailCountUp to={Math.round(latest.security.precision * 100)} suffix="%" /></strong>
              <span className="pt-eval-tile__sub">Recall: {Math.round(latest.security.recall * 100)}%</span>
            </PagetrailSpotlightCard>
            <PagetrailSpotlightCard className="pt-eval-tile">
              <span className="pt-eval-tile__label"><Activity size={13} style={{ verticalAlign: "middle" }} /> Tool Accuracy</span>
              <strong className="pt-eval-tile__value"><PagetrailCountUp to={Math.round(latest.tool_calling.tool_selection_accuracy * 100)} suffix="%" /></strong>
              <span className="pt-eval-tile__sub">Workflow: {Math.round(latest.workflows.completion_rate * 100)}%</span>
            </PagetrailSpotlightCard>
            <PagetrailSpotlightCard className="pt-eval-tile">
              <span className="pt-eval-tile__label"><Clock size={13} style={{ verticalAlign: "middle" }} /> Provider Class.</span>
              <strong className="pt-eval-tile__value"><PagetrailCountUp to={Math.round(latest.providers.classification_accuracy * 100)} suffix="%" /></strong>
              <span className="pt-eval-tile__sub">{history.length} recorded runs</span>
            </PagetrailSpotlightCard>
          </div>
        ) : (
          <p className="operations-empty">No evaluation runs recorded yet. Click "Run Evaluation Suite" to execute.</p>
        )}
        {latest && (
          <p style={{ fontSize: "0.82rem", opacity: 0.78, marginTop: "0.65rem" }}>
            Dataset v{latest.dataset_version}
            {latest.evaluation_category ? ` · ${latest.evaluation_category}` : ""}
            {latest.model_identifiers?.length ? ` · Models: ${latest.model_identifiers.join(", ")}` : ""}
            {latest.run_id ? ` · Run #${latest.run_id}` : ""}
          </p>
        )}
        {latest && latest.regression_warnings.length > 0 && (
          <div className="operations-error" style={{ marginTop: "0.75rem" }}>
            Regression warnings: {latest.regression_warnings.join("; ")}
          </div>
        )}
      </section>
    );
  }

