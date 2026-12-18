import { useCallback, useEffect, useState, type FormEvent } from "react";
import { RefreshCw, CheckCircle2, XCircle, AlertTriangle, MessageSquare } from "lucide-react";
import { SkeletonReveal } from "../transitions/motion";

type AuthenticatedFetch = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

type SubView = "understanding" | "my-work" | "meetings" | "reconciliation" | "operations" | "reports";

type ProjectUnderstanding = {
  project_id: number;
  project_name: string;
  status: string;
  generated_at: string;
  evidence: Record<string, number>;
  derived: {
    purpose: string;
    technology_stack: string[];
    active_tasks: Array<{ id: number; title: string; status: string; priority: string; due_date: string | null }>;
    risks_and_blockers: Array<{ category: string; summary: string }>;
  };
  confirmed_decisions: Array<{ id?: number; category: string; statement: string; confirmed_by?: string; confirmed_at?: string }>;
  freshness: { is_stale: boolean; stale_sources: string[]; stale_threshold_hours: number };
  provenance: Array<{ source_type: string; source_id: string; label: string; updated_at: string | null; commit_sha: string | null; stale: boolean }>;
};

type PersonalWorkspace = {
  project_role: string;
  active_tasks: Array<{ source_id: number; title: string; status: string; priority: string; due_date: string | null }>;
  blocked_tasks: Array<{ source_id: number; title: string }>;
  overdue_tasks: Array<{ source_id: number; title: string; due_date: string | null }>;
  upcoming_deadlines: Array<{ source_id: number; title: string; due_date: string | null }>;
  blocking_dependencies: Array<{ task_id: number; task_title: string; depends_on_title: string; depends_on_status: string }>;
  suggested_next_actions: Array<{ kind: string; text: string }>;
};

type MeetingIntel = {
  meeting_count: number;
  total_extracted_items: number;
  notes: Array<{
    id: number;
    title: string;
    meeting_date: string | null;
    items: Array<{
      item_id: string;
      category: string;
      text: string;
      potential_owner: string | null;
      explicit_deadline: string | null;
      confidence: string;
      review_status: string;
    }>;
  }>;
};

type ReconciliationData = {
  finding_count: number;
  findings: Array<{ classification: string; summary: string; task_id?: number | null }>;
  task_links: Array<{ task_id: number; task_title: string; issues: Array<{ number: number; title: string }>; pull_requests: Array<{ number: number; title: string }> }>;
};

type OperationItem = {
  approval_id: number;
  agent_run_id: number;
  goal: string;
  action_type: string;
  action_payload: Record<string, unknown>;
  status: string;
  run_status: string;
  requested_at: string | null;
  result?: { verified?: boolean; outcome?: Record<string, unknown> } | null;
};

type ReportData = {
  report_type: string;
  generated_at: string;
  reporting_period: string;
  metrics: Record<string, number>;
  interpretation?: string;
  stale_or_unavailable_sources?: string[];
};

export default function ProjectIntelligencePanel({
  projectId,
  authenticatedFetch,
  navigate,
}: {
  projectId: number;
  authenticatedFetch: AuthenticatedFetch;
  navigate: (path: string) => void;
}) {
  const [view, setView] = useState<SubView>("understanding");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [understanding, setUnderstanding] = useState<ProjectUnderstanding | null>(null);
  const [workspace, setWorkspace] = useState<PersonalWorkspace | null>(null);
  const [meetings, setMeetings] = useState<MeetingIntel | null>(null);
  const [reconciliation, setReconciliation] = useState<ReconciliationData | null>(null);
  const [operations, setOperations] = useState<OperationItem[]>([]);
  const [projectReport, setProjectReport] = useState<ReportData | null>(null);
  const [personalReport, setPersonalReport] = useState<ReportData | null>(null);
  const [decisionText, setDecisionText] = useState("");
  const [proposalTitle, setProposalTitle] = useState("");

  const loadView = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      if (view === "understanding") {
        const res = await authenticatedFetch(`/api/projects/${projectId}/intelligence/understanding`);
        if (!res.ok) throw new Error("Unable to load project understanding.");
        setUnderstanding(await res.json());
      } else if (view === "my-work") {
        const res = await authenticatedFetch(`/api/projects/${projectId}/intelligence/personal-workspace`);
        if (!res.ok) throw new Error("Unable to load personal workspace.");
        setWorkspace(await res.json());
      } else if (view === "meetings") {
        const res = await authenticatedFetch(`/api/projects/${projectId}/intelligence/meetings`);
        if (!res.ok) throw new Error("Unable to load meeting intelligence.");
        setMeetings(await res.json());
      } else if (view === "reconciliation") {
        const res = await authenticatedFetch(`/api/projects/${projectId}/intelligence/reconciliation`);
        if (!res.ok) throw new Error("Unable to load task reconciliation.");
        setReconciliation(await res.json());
      } else if (view === "operations") {
        const res = await authenticatedFetch(`/api/projects/${projectId}/operations`);
        if (!res.ok) throw new Error("Unable to load project operations.");
        const data = await res.json();
        setOperations(data.items ?? []);
      } else if (view === "reports") {
        const [projRes, persRes] = await Promise.all([
          authenticatedFetch(`/api/projects/${projectId}/intelligence/reports/project`),
          authenticatedFetch(`/api/projects/${projectId}/intelligence/reports/personal`),
        ]);
        if (!projRes.ok || !persRes.ok) throw new Error("Unable to load engineering reports.");
        setProjectReport(await projRes.json());
        setPersonalReport(await persRes.json());
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load project intelligence.");
    } finally {
      setLoading(false);
    }
  }, [authenticatedFetch, projectId, view]);

  useEffect(() => {
    void loadView();
  }, [loadView]);

  const handleConfirmDecision = async (event: FormEvent) => {
    event.preventDefault();
    if (!decisionText.trim()) return;
    setError("");
    const res = await authenticatedFetch(`/api/projects/${projectId}/intelligence/understanding/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category: "decision", statement: decisionText.trim() }),
    });
    if (!res.ok) {
      setError("Unable to save confirmed decision.");
      return;
    }
    setDecisionText("");
    await loadView();
  };

  const handleReviewMeetingItem = async (noteId: number, itemId: string, reviewStatus: "confirmed" | "dismissed") => {
    setError("");
    const res = await authenticatedFetch(
      `/api/projects/${projectId}/intelligence/meetings/${noteId}/items/${itemId}/review`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ review_status: reviewStatus }),
      },
    );
    if (!res.ok) {
      setError("Unable to update meeting item review.");
      return;
    }
    await loadView();
  };

  const handleProposeTask = async (event: FormEvent) => {
    event.preventDefault();
    if (!proposalTitle.trim()) return;
    setError("");
    const res = await authenticatedFetch(`/api/projects/${projectId}/operations/propose`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action_type: "create_task",
        action_payload: { title: proposalTitle.trim(), priority: "medium" },
        goal: `Create task: ${proposalTitle.trim()}`,
      }),
    });
    if (!res.ok) {
      setError("Unable to create operation proposal.");
      return;
    }
    setProposalTitle("");
    await loadView();
  };

  const handleDecideOperation = async (approvalId: number, approve: boolean) => {
    setError("");
    const res = await authenticatedFetch(`/api/projects/${projectId}/operations/${approvalId}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approve }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      setError(typeof errData.detail === "string" ? errData.detail : "Unable to process operation decision.");
      return;
    }
    await loadView();
  };

  const askAgentAbout = (promptText: string) => {
    navigate(`/app?prompt=${encodeURIComponent(promptText)}`);
  };

  return (
    <section className="operations-panel" aria-label="Project Intelligence">
      <div className="operations-panel-header">
        <h2>Project Intelligence & Coordination</h2>
        <button type="button" onClick={() => void loadView()} disabled={loading}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      <nav className="project-tabs" aria-label="Intelligence sections">
        {(
          [
            ["understanding", "Understanding"],
            ["my-work", "My Work"],
            ["meetings", "Meetings"],
            ["reconciliation", "Coordination"],
            ["operations", "Operations"],
            ["reports", "Reports"],
          ] as const
        ).map(([id, label]) => (
          <button key={id} type="button" className={view === id ? "active" : ""} onClick={() => setView(id)}>
            {label}
          </button>
        ))}
      </nav>

      {error && <p className="operations-error" role="alert">{error}</p>}
      <SkeletonReveal
        loading={loading}
        skeleton={
          <div aria-label={`Loading ${view}`}>
            <div className="t-skel-bar" />
            <div className="t-skel-bar t-skel-bar--med" />
            <div className="t-skel-bar t-skel-bar--short" />
          </div>
        }
      >
        <div>

          {!loading && view === "understanding" && understanding && (
            <div className="operations-stack">
              <p>{understanding.derived.purpose}</p>
              {understanding.derived.technology_stack.length > 0 && (
                <p><strong>Stack:</strong> {understanding.derived.technology_stack.join(" · ")}</p>
              )}
              {understanding.freshness.is_stale && (
                <p className="operations-error">
                  <AlertTriangle size={14} /> Stale sources: {understanding.freshness.stale_sources.join(", ")}
                </p>
              )}
              <div>
                <h3>Confirmed Decisions ({understanding.confirmed_decisions.length})</h3>
                {understanding.confirmed_decisions.map((d, idx) => (
                  <div key={d.id ?? idx} className="task-row">
                    <span>[{d.category}] {d.statement}</span>
                    <small>{d.confirmed_by || "member"}</small>
                  </div>
                ))}
                <form className="operations-inline-form" onSubmit={handleConfirmDecision}>
                  <input
                    value={decisionText}
                    onChange={(e) => setDecisionText(e.target.value)}
                    placeholder="Confirm a project decision or correction..."
                    aria-label="Confirm project decision"
                  />
                  <button type="submit">Confirm decision</button>
                </form>
              </div>
              <div>
                <h3>Provenance ({understanding.provenance.length} sources)</h3>
                {understanding.provenance.slice(0, 8).map((src, idx) => (
                  <div key={`${src.source_type}-${src.source_id}-${idx}`} className="task-row">
                    <span>{src.label} ({src.source_type})</span>
                    <small>{src.commit_sha ? src.commit_sha.slice(0, 7) : src.stale ? "stale" : "fresh"}</small>
                  </div>
                ))}
              </div>
            </div>
          )}

          {!loading && view === "my-work" && workspace && (
            <div className="operations-stack">
              <p><strong>Project role:</strong> {workspace.project_role}</p>
              <h3>My Active Tasks ({workspace.active_tasks.length})</h3>
              {workspace.active_tasks.length === 0 ? (
                <p className="operations-empty">No active tasks assigned to you.</p>
              ) : (
                workspace.active_tasks.map((t) => (
                  <div key={t.source_id} className="task-row">
                    <span>#{t.source_id} {t.title} ({t.priority})</span>
                    <button
                      type="button"
                      onClick={() => askAgentAbout(`Investigate task #${t.source_id}: ${t.title}`)}
                    >
                      <MessageSquare size={13} /> Ask agent
                    </button>
                  </div>
                ))
              )}
              <h3>Suggested Next Actions (AI Recommendations)</h3>
              {workspace.suggested_next_actions.map((s, idx) => (
                <div key={idx} className="task-row">
                  <span>{s.text}</span>
                  <small>recommendation</small>
                </div>
              ))}
            </div>
          )}

          {!loading && view === "meetings" && meetings && (
            <div className="operations-stack">
              <p>{meetings.meeting_count} meeting note(s) · {meetings.total_extracted_items} extracted item(s)</p>
              {meetings.notes.map((note) => (
                <div key={note.id} className="operations-panel">
                  <h3>{note.title}</h3>
                  {note.items.length === 0 ? (
                    <p className="operations-empty">No structured items extracted.</p>
                  ) : (
                    note.items.map((item) => (
                      <div key={item.item_id} className="task-row">
                        <span>
                          <strong>[{item.category}]</strong> {item.text} ({item.review_status})
                        </span>
                        {item.review_status === "candidate" && (
                          <span>
                            <button type="button" onClick={() => void handleReviewMeetingItem(note.id, item.item_id, "confirmed")}>
                              <CheckCircle2 size={13} /> Confirm
                            </button>
                            <button type="button" onClick={() => void handleReviewMeetingItem(note.id, item.item_id, "dismissed")}>
                              <XCircle size={13} /> Dismiss
                            </button>
                          </span>
                        )}
                      </div>
                    ))
                  )}
                </div>
              ))}
            </div>
          )}

          {!loading && view === "reconciliation" && reconciliation && (
            <div className="operations-stack">
              <p>{reconciliation.finding_count} coordination finding(s)</p>
              {reconciliation.findings.map((f, idx) => (
                <div key={idx} className="task-row">
                  <span><strong>[{f.classification}]</strong> {f.summary}</span>
                </div>
              ))}
            </div>
          )}

          {!loading && view === "operations" && (
            <div className="operations-stack">
              <form className="operations-inline-form" onSubmit={handleProposeTask}>
                <input
                  value={proposalTitle}
                  onChange={(e) => setProposalTitle(e.target.value)}
                  placeholder="Propose new task (requires manager approval)..."
                  aria-label="Propose task title"
                />
                <button type="submit">Propose task</button>
              </form>
              {operations.length === 0 ? (
                <p className="operations-empty">No operation proposals yet.</p>
              ) : (
                operations.map((op) => (
                  <div key={op.approval_id} className="task-row">
                    <span>
                      <strong>{op.action_type}</strong> — {op.goal} ({op.status})
                    </span>
                    {op.status === "pending" && (
                      <span>
                        <button type="button" onClick={() => void handleDecideOperation(op.approval_id, true)}>
                          <CheckCircle2 size={13} /> Approve
                        </button>
                        <button type="button" onClick={() => void handleDecideOperation(op.approval_id, false)}>
                          <XCircle size={13} /> Reject
                        </button>
                      </span>
                    )}
                  </div>
                ))
              )}
            </div>
          )}

          {!loading && view === "reports" && (
            <div className="operations-stack">
              {projectReport && (
                <div className="operations-panel">
                  <h3>Project Report ({projectReport.reporting_period})</h3>
                  <p>{projectReport.interpretation}</p>
                  <small>Generated: {projectReport.generated_at}</small>
                </div>
              )}
              {personalReport && (
                <div className="operations-panel">
                  <h3>Personal Report ({personalReport.reporting_period})</h3>
                  <p>
                    Active: {personalReport.metrics.active_count ?? 0} · Completed: {personalReport.metrics.completed_count ?? 0} · Blocked: {personalReport.metrics.blocked_count ?? 0}
                  </p>
                  <small>Generated: {personalReport.generated_at}</small>
                </div>
              )}
            </div>
          )}
        </div>
      </SkeletonReveal>
    </section>
  );
}

