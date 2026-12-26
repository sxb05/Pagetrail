import { useCallback, useEffect, useState, type FormEvent } from "react";
import { GitPullRequest, Play, RefreshCw, ShieldCheck, XCircle, CheckCircle2, FileCode2 } from "lucide-react";
import { PagetrailStarButton } from "./PagetrailSurfacePrimitives";

const LIFECYCLE_STEPS = [
  { key: "INVESTIGATE", label: "Investigate & Plan", states: ["REQUESTED", "INVESTIGATING"] },
  { key: "EXEC_APPROVAL", label: "Execution Approval", states: ["AWAITING_EXECUTION_APPROVAL"] },
  { key: "PATCH", label: "Patch & Diff", states: ["PATCH_GENERATING", "PATCH_READY"] },
  { key: "VALIDATE", label: "Isolated Validation", states: ["VALIDATION_PENDING", "VALIDATION_FAILED"] },
  { key: "PUB_APPROVAL", label: "Publication Approval", states: ["AWAITING_PUBLICATION_APPROVAL", "PUBLISHING"] },
  { key: "PR_CI", label: "PR & CI", states: ["PULL_REQUEST_CREATED", "CI_RUNNING", "CI_FAILED", "COMPLETED"] },
] as const;

function stepIndexForState(workflowState: string): number {
  const idx = LIFECYCLE_STEPS.findIndex((step) => (step.states as readonly string[]).includes(workflowState));
  return idx;
}

type AuthenticatedFetch = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

type RepoOption = {
  id: number;
  repository_full_name: string;
};

type AutonomousRun = {
  run_id: number;
  project_id: number;
  workflow_state: string;
  repository_id: number;
  repository_full_name: string;
  issue_number: number | null;
  base_branch: string;
  base_commit_sha: string;
  target_branch: string | null;
  plan?: {
    problem_statement?: string;
    evidence_references?: string[];
    suspected_root_cause?: string;
    proposed_changes?: string[];
    security_implications?: string[];
  } | null;
  patch_diff?: string | null;
  patch_sha256?: string | null;
  modified_files?: string[];
  validation_result?: {
    passed: boolean;
    summary: string;
    tests: Array<{ name?: string; exit_status?: number; duration_ms?: number }>;
  } | null;
  pull_request?: {
    number?: number;
    html_url?: string;
    target_branch?: string;
    status?: string;
  } | null;
  ci_status?: {
    total_checks?: number;
    failed_checks?: string[];
    pending_checks?: string[];
  } | null;
  approvals: Array<{
    id: number;
    action_type: string;
    status: string;
    expires_at: string | null;
  }>;
};

export default function AutonomousEngineeringPanel({
  projectId,
  authenticatedFetch,
}: {
  projectId: number;
  authenticatedFetch: AuthenticatedFetch;
}) {
  const [repos, setRepos] = useState<RepoOption[]>([]);
  const [runs, setRuns] = useState<AutonomousRun[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<number | "">("");
  const [issueNumber, setIssueNumber] = useState("");
  const [goal, setGoal] = useState("");
  const [diffText, setDiffText] = useState("");
  const [targetBranch, setTargetBranch] = useState("pagetrail/fix-issue");
  const [prTitle, setPrTitle] = useState("");
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const loadData = useCallback(async () => {
    setError("");
    try {
      const [repoRes, runsRes] = await Promise.all([
        authenticatedFetch(`/api/projects/${projectId}/integrations/github/repositories`),
        authenticatedFetch(`/api/projects/${projectId}/autonomous/runs`),
      ]);
      if (repoRes.ok) {
        const rData = await repoRes.json();
        const items = (rData.repositories ?? rData ?? []) as RepoOption[];
        setRepos(items);
        if (items.length > 0 && selectedRepoId === "") {
          setSelectedRepoId(items[0].id);
        }
      }
      if (runsRes.ok) {
        const runData = await runsRes.json();
        setRuns(runData.items ?? []);
      }
    } catch {
      setError("Unable to load autonomous engineering runs.");
    }
  }, [authenticatedFetch, projectId, selectedRepoId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const startInvestigation = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedRepoId || !goal.trim()) return;
    setBusy(true);
    setError("");
    setStatusMsg("");
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/investigate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          repository_id: Number(selectedRepoId),
          issue_number: issueNumber.trim() ? Number(issueNumber.trim()) : null,
          goal: goal.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to start investigation.");
      setStatusMsg(`Investigation #${data.run_id} ready (${data.workflow_state}).`);
      setGoal("");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Investigation failed.");
    } finally {
      setBusy(false);
    }
  };

  const approveExecution = async (run: AutonomousRun, approvalId: number) => {
    setBusy(true);
    setError("");
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/runs/${run.run_id}/approve-execution`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          approval_id: approvalId,
          diff_text: diffText,
          target_branch: targetBranch,
          pr_title: prTitle || run.plan?.problem_statement || "Pagetrail autonomous fix",
          pr_body: `Automated PR prepared by Pagetrail for run #${run.run_id}.`,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Patch validation/approval failed.");
      setStatusMsg(`Patch validated (${data.patch_sha256?.slice(0, 12)}).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Execution approval failed.");
    } finally {
      setBusy(false);
    }
  };

  const dispatchValidation = async (runId: number) => {
    setBusy(true);
    setError("");
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/runs/${runId}/validate`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Validation dispatch failed.");
      setStatusMsg(`Isolated validation dispatched (${data.workflow_state}).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Validation failed.");
    } finally {
      setBusy(false);
    }
  };

  const publishPr = async (runId: number, approvalId: number) => {
    setBusy(true);
    setError("");
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/runs/${runId}/publish`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approval_id: approvalId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "PR publication failed.");
      setStatusMsg(`Publication triggered (${data.workflow_state}).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Publish failed.");
    } finally {
      setBusy(false);
    }
  };

  const checkCi = async (runId: number) => {
    setBusy(true);
    setError("");
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/runs/${runId}/ci-status`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "CI check failed.");
      setStatusMsg(`CI status updated: ${data.workflow_state}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "CI check failed.");
    } finally {
      setBusy(false);
    }
  };

  const cancelRun = async (runId: number) => {
    setBusy(true);
    try {
      const res = await authenticatedFetch(`/api/projects/${projectId}/autonomous/runs/${runId}/cancel`, { method: "POST" });
      if (res.ok) {
        setStatusMsg(`Cancelled run #${runId}.`);
        await loadData();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <section className="operations-panel">
        <div className="operations-panel-header">
          <h2>Autonomous Engineering Execution</h2>
          <button type="button" onClick={() => void loadData()} disabled={busy}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        {statusMsg && <div className="integrations-banner integrations-banner--success">{statusMsg}</div>}
        {error && <div className="operations-error integrations-banner">{error}</div>}
        <form onSubmit={startInvestigation} className="operations-form" style={{ marginTop: "0.75rem" }}>
          <select value={selectedRepoId} onChange={(e) => setSelectedRepoId(e.target.value ? Number(e.target.value) : "")}>
            {repos.length === 0 && <option value="">No linked GitHub repository</option>}
            {repos.map((r) => (
              <option key={r.id} value={r.id}>{r.repository_full_name}</option>
            ))}
          </select>
          <input
            type="number"
            placeholder="Issue # (optional)"
            value={issueNumber}
            onChange={(e) => setIssueNumber(e.target.value)}
          />
          <input
            type="text"
            placeholder="Describe engineering goal (e.g. Investigate issue #42 and prepare fix)"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            required
          />
          <button type="submit" className="operations-primary" disabled={busy || !selectedRepoId}>
            <Play size={14} /> Start Investigation
          </button>
        </form>
      </section>

      {runs.map((run) => {
        const pendingExec = run.approvals.find((a) => a.action_type === "autonomous_execution" && a.status === "pending");
        const pendingPub = run.approvals.find((a) => a.action_type === "autonomous_publication" && a.status === "pending");
        const currentStepIdx = stepIndexForState(run.workflow_state);
        const isTerminalError = ["VALIDATION_FAILED", "CI_FAILED", "FAILED", "EXPIRED", "CANCELLED"].includes(run.workflow_state);
        return (
          <section key={run.run_id} className="operations-panel">
            <div className="operations-panel-header">
              <div>
                <strong>Run #{run.run_id} · {run.repository_full_name}</strong>{" "}
                <span className={`pt-status-pill ${isTerminalError ? "pt-status-pill--error" : run.workflow_state === "COMPLETED" ? "pt-status-pill--connected" : "pt-status-pill--warning"}`}>{run.workflow_state}</span>
                <div style={{ fontSize: "0.8rem", opacity: 0.75, marginTop: "0.2rem" }}>
                  Base: {run.base_branch} @ {run.base_commit_sha.slice(0, 10)}
                  {run.patch_sha256 ? ` · Patch SHA-256: ${run.patch_sha256.slice(0, 12)}` : ""}
                </div>
              </div>
              {!["COMPLETED", "CANCELLED", "FAILED", "EXPIRED"].includes(run.workflow_state) && (
                <button type="button" onClick={() => void cancelRun(run.run_id)} disabled={busy}>
                  <XCircle size={14} /> Cancel
                </button>
              )}
            </div>

            <div className="pt-lifecycle-stepper" aria-label="Autonomous workflow lifecycle">
              {LIFECYCLE_STEPS.map((step, idx) => {
                const isDone = run.workflow_state === "COMPLETED" || (currentStepIdx > idx);
                const isActive = currentStepIdx === idx && run.workflow_state !== "COMPLETED";
                const isErr = isActive && isTerminalError;
                const cls = isErr
                  ? "pt-lifecycle-step pt-lifecycle-step--error"
                  : isDone
                    ? "pt-lifecycle-step pt-lifecycle-step--done"
                    : isActive
                      ? "pt-lifecycle-step pt-lifecycle-step--active"
                      : "pt-lifecycle-step";
                return (
                  <span key={step.key} className={cls}>
                    {idx + 1}. {step.label}
                  </span>
                );
              })}
            </div>

            {run.plan && (
              <div style={{ marginTop: "0.5rem", fontSize: "0.9rem" }}>
                <strong>Plan:</strong> {run.plan.problem_statement}
                {run.plan.evidence_references && (
                  <div style={{ fontSize: "0.8rem", opacity: 0.78 }}>
                    Evidence: {run.plan.evidence_references.join(", ")}
                  </div>
                )}
              </div>
            )}

            {pendingExec && (
              <div style={{ marginTop: "0.75rem", display: "grid", gap: "0.5rem" }}>
                <input
                  type="text"
                  placeholder="Target branch (e.g. pagetrail/fix-42)"
                  value={targetBranch}
                  onChange={(e) => setTargetBranch(e.target.value)}
                />
                <input
                  type="text"
                  placeholder="PR title"
                  value={prTitle}
                  onChange={(e) => setPrTitle(e.target.value)}
                />
                <textarea
                  rows={5}
                  placeholder="Paste unified diff (--- a/file ... +++ b/file ... @@ ...)"
                  value={diffText}
                  onChange={(e) => setDiffText(e.target.value)}
                />
                <PagetrailStarButton type="button" disabled={busy} onClick={() => void approveExecution(run, pendingExec.id)}>
                  <ShieldCheck size={14} /> Approve Execution & Validate Diff
                </PagetrailStarButton>
              </div>
            )}

            {run.patch_diff && (
              <details style={{ marginTop: "0.65rem" }}>
                <summary><FileCode2 size={14} style={{ verticalAlign: "middle" }} /> Diff ({run.modified_files?.join(", ")})</summary>
                <pre className="pt-diff-preview">{run.patch_diff}</pre>
              </details>
            )}

            {run.workflow_state === "PATCH_READY" && (
              <button type="button" style={{ marginTop: "0.5rem" }} disabled={busy} onClick={() => void dispatchValidation(run.run_id)}>
                Dispatch Isolated GitHub Validation
              </button>
            )}

            {run.validation_result && (
              <div style={{ marginTop: "0.5rem", fontSize: "0.85rem" }}>
                {run.validation_result.passed ? <CheckCircle2 size={14} /> : <XCircle size={14} />} Validation:{" "}
                {run.validation_result.passed ? "PASSED" : "FAILED"} — {run.validation_result.summary}
              </div>
            )}

            {pendingPub && (
              <PagetrailStarButton type="button" style={{ marginTop: "0.5rem" }} disabled={busy} onClick={() => void publishPr(run.run_id, pendingPub.id)}>
                <GitPullRequest size={14} /> Approve & Publish Pull Request
              </PagetrailStarButton>
            )}

            {run.pull_request && (
              <div style={{ marginTop: "0.5rem", fontSize: "0.88rem" }}>
                PR: {run.pull_request.html_url ? <a href={run.pull_request.html_url} target="_blank" rel="noreferrer">#{run.pull_request.number}</a> : run.pull_request.target_branch}
                <button type="button" style={{ marginLeft: "0.75rem" }} disabled={busy} onClick={() => void checkCi(run.run_id)}>
                  Check CI Status
                </button>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}

