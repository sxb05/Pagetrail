import { useCallback, useEffect, useState } from "react";
import { RefreshCw, Unplug, Play, ShieldCheck, Activity, Clock } from "lucide-react";
import { savePendingOAuthState } from "./WorkspaceOAuthCallback";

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
  authenticatedFetch,
}: {
  projectId: number;
  authenticatedFetch: AuthenticatedFetch;
}) {
  const [providers, setProviders] = useState<WorkspaceProviderItem[]>([]);
  const [timeline, setTimeline] = useState<TimelineEvent[]>([]);
  const [providerFilter, setProviderFilter] = useState<string>("");
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [busyProvider, setBusyProvider] = useState<string | null>(null);
  const [scopeInputs, setScopeInputs] = useState<Record<string, string>>({});

  const loadData = useCallback(async () => {
    setErrorMsg("");
    try {
      const [provRes, tlRes] = await Promise.all([
        authenticatedFetch("/api/integrations/providers"),
        authenticatedFetch(
          `/api/projects/${projectId}/timeline${providerFilter ? `?provider=${encodeURIComponent(providerFilter)}` : ""}`,
        ),
      ]);
      if (provRes.ok) {
        const provData = await provRes.json();
        setProviders((provData.providers ?? []).filter((p: WorkspaceProviderItem) => p.provider !== "github"));
      }
      if (tlRes.ok) {
        const tlData = await tlRes.json();
        setTimeline(tlData.events ?? []);
      }
    } catch {
      setErrorMsg("Unable to load workspace integrations.");
    }
  }, [authenticatedFetch, projectId, providerFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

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
      const res = await authenticatedFetch(`/api/integrations/${provider}/sync`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, max_results: 20 }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Sync failed for ${provider}.`);
      setStatusMsg(`Synced ${data.retrieved ?? 0} items (${data.inserted ?? 0} new) from ${provider}.`);
      await loadData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Sync failed.");
    } finally {
      setBusyProvider(null);
    }
  };

  const saveScope = async (provider: string) => {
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
    if (res.ok) {
      setStatusMsg(`Updated ${provider} scope filter.`);
      await loadData();
    } else {
      const d = await res.json().catch(() => ({}));
      setErrorMsg(d.detail || "Unable to update scope.");
    }
  };

  const disconnect = async (provider: string) => {
    const res = await authenticatedFetch(`/api/integrations/providers/${provider}`, { method: "DELETE" });
    if (res.ok) {
      setStatusMsg(`Disconnected ${provider}.`);
      await loadData();
    }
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
        <div className="task-table">
          {providers.map((p) => {
            const isConnected = p.connection_status === "active";
            return (
              <div key={p.provider} className="task-table-row" style={{ alignItems: "flex-start", gap: "0.75rem" }}>
                <div style={{ flex: 1 }}>
                  <strong>{p.display_name}</strong>{" "}
                  <span className={`status status-${isConnected ? "done" : "todo"}`}>{p.status_detail}</span>
                  <div style={{ fontSize: "0.82rem", opacity: 0.78, marginTop: "0.25rem" }}>
                    Scopes: {p.required_scopes.join(", ")}
                    {p.last_sync_at ? ` · Last sync: ${new Date(p.last_sync_at).toLocaleString()}` : ""}
                    {!p.credentials_configured && p.missing_env.length > 0
                      ? ` · Missing env: ${p.missing_env.join(", ")}`
                      : ""}
                    {p.last_error ? ` · Error: ${p.last_error}` : ""}
                  </div>
                  {isConnected && (
                    <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem", flexWrap: "wrap" }}>
                      <input
                        type="text"
                        placeholder={
                          p.provider === "google_calendar"
                            ? "Calendars (e.g. primary)"
                            : p.provider === "slack"
                              ? "Channel IDs (e.g. C01ENG)"
                              : "Mail queries"
                        }
                        value={scopeInputs[p.provider] ?? ""}
                        onChange={(e) => setScopeInputs((prev) => ({ ...prev, [p.provider]: e.target.value }))}
                      />
                      <button type="button" onClick={() => void saveScope(p.provider)}>Save scope</button>
                    </div>
                  )}
                </div>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  {p.credentials_configured && p.implemented_sync && !isConnected && (
                    <button type="button" disabled={busyProvider === p.provider} onClick={() => void startOAuth(p.provider)}>
                      Connect
                    </button>
                  )}
                  {isConnected && (
                    <>
                      <button type="button" disabled={busyProvider === p.provider} onClick={() => void syncProvider(p.provider)}>
                        Sync
                      </button>
                      <button type="button" onClick={() => void disconnect(p.provider)}>
                        <Unplug size={14} /> Disconnect
                      </button>
                    </>
                  )}
                </div>
              </div>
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
  authenticatedFetch,
}: {
  authenticatedFetch: AuthenticatedFetch;
}) {
  const [latest, setLatest] = useState<EvaluationReport | null>(null);
  const [history, setHistory] = useState<EvaluationReport[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");

  const loadHistory = useCallback(async () => {
    setError("");
    try {
      const res = await authenticatedFetch("/api/evaluations/history");
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || "Unable to load evaluation history.");
      }
      const data = await res.json();
      setLatest(data.latest ?? null);
      setHistory(data.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load evaluations.");
    }
  }, [authenticatedFetch]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const runSuite = async () => {
    setRunning(true);
    setError("");
    try {
      const res = await authenticatedFetch("/api/evaluations/run", { method: "POST" });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || "Evaluation run failed.");
      }
      const report = (await res.json()) as EvaluationReport;
      setLatest(report);
      setHistory((prev) => [...prev, report]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation run failed.");
    } finally {
      setRunning(false);
    }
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
        <div className="operations-grid" style={{ marginTop: "0.75rem" }}>
          <article>
            <Activity size={18} />
            <span>RAG Hit / Precision</span>
            <strong>{Math.round(latest.rag.hit_rate * 100)}% / {Math.round(latest.rag.context_precision * 100)}%</strong>
          </article>
          <article>
            <ShieldCheck size={18} />
            <span>Security P / R</span>
            <strong>{Math.round(latest.security.precision * 100)}% / {Math.round(latest.security.recall * 100)}%</strong>
          </article>
          <article>
            <Activity size={18} />
            <span>Tool / Workflow</span>
            <strong>{Math.round(latest.tool_calling.tool_selection_accuracy * 100)}% / {Math.round(latest.workflows.completion_rate * 100)}%</strong>
          </article>
          <article>
            <Clock size={18} />
            <span>Provider Class. / Runs</span>
            <strong>{Math.round(latest.providers.classification_accuracy * 100)}% ({history.length} runs)</strong>
          </article>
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

