import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  CircleAlert,
  Clock3,
  FileCode2,
  FilterX,
  GitBranch,
  History,
  Info,
  LoaderCircle,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQuery } from "@tanstack/react-query";
import {
  createRepositoryScan,
  getRepositoryScan,
  listActiveGitHubConnections,
  listLinkedRepositories,
  listRepositoryScans,
  newIdempotencyKey,
  type AuthenticatedFetch,
} from "./repositoryHealthApi";
import { getErrorMessage } from "../apiQuery";
import { queryClient, queryTimes } from "../queryClient";
import { queryKeys } from "../queryKeys";
import type {
  AgentRun,
  EngineeringFinding,
  FindingCategory,
  FindingSeverity,
  GitHubConnection,
  LinkedRepository,
  RemediationSuggestion,
} from "./repositoryHealthTypes";
import "./repository-health.css";

type Props = {
  projectId: number;
  projectName: string;
  organizationId: number;
  sessionId: string;
  authenticatedFetch: AuthenticatedFetch;
  onOpenIntegrations: () => void;
};

const SEVERITIES: FindingSeverity[] = ["critical", "high", "medium", "low", "info"];
const CATEGORIES: FindingCategory[] = [
  "architecture",
  "security",
  "authentication",
  "authorization",
  "database",
  "performance",
  "dependencies",
  "maintainability",
  "configuration",
  "testing",
];
const SEVERITY_RANK: Record<FindingSeverity, number> = {
  critical: 0,
  high: 1,
  medium: 2,
  low: 3,
  info: 4,
};

function runRepositoryId(run: AgentRun): number | null {
  const value = run.execution_plan?.repository_id;
  return typeof value === "number" ? value : run.result?.repository_id ?? null;
}

function runCommit(run: AgentRun): string {
  const value = run.result?.commit_sha ?? run.execution_plan?.commit_sha;
  return typeof value === "string" ? value : "";
}

function runBranch(run: AgentRun): string {
  const value = run.result?.default_branch ?? run.execution_plan?.default_branch;
  return typeof value === "string" ? value : "";
}

function runRepositoryName(run: AgentRun): string {
  const value = run.result?.repository ?? run.execution_plan?.repository;
  return typeof value === "string" ? value : "Repository";
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "Not available";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Not available"
    : new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
}

function shortSha(value: string): string {
  return value ? value.slice(0, 8) : "—";
}

function connectionIsActive(
  repository: LinkedRepository,
  connections: GitHubConnection[],
): boolean {
  return (
    repository.is_active &&
    connections.some(
      (connection) =>
        connection.id === repository.integration_connection_id &&
        connection.connection_status === "active",
    )
  );
}

function findingsForRun(run: AgentRun | null): EngineeringFinding[] {
  return run?.result?.findings ?? [];
}

function suggestionsForRun(run: AgentRun | null): RemediationSuggestion[] {
  return run?.result?.remediation_suggestions ?? [];
}

export default function RepositoryHealth({
  projectId,
  projectName,
  organizationId,
  sessionId,
  authenticatedFetch,
  onOpenIntegrations,
}: Props) {
  const reducedMotion = useReducedMotion();
  const repositoriesQuery = useQuery({
    queryKey: queryKeys.githubProjectRepositories(sessionId, projectId),
    queryFn: ({ signal }) =>
      listLinkedRepositories(authenticatedFetch, projectId, signal),
    staleTime: queryTimes.githubMetadata,
  });
  const connectionsQuery = useQuery({
    queryKey: queryKeys.githubOrganizationConnections(sessionId, organizationId),
    queryFn: ({ signal }) =>
      listActiveGitHubConnections(authenticatedFetch, organizationId, signal),
    staleTime: queryTimes.githubMetadata,
  });
  const scansQuery = useQuery({
    queryKey: queryKeys.repositoryScans(sessionId, projectId),
    queryFn: ({ signal }) => listRepositoryScans(authenticatedFetch, projectId, signal),
    staleTime: queryTimes.repositoryScans,
  });
  const repositories = repositoriesQuery.data ?? [];
  const connections = connectionsQuery.data ?? [];
  const runs = scansQuery.data?.items ?? [];
  const loading =
    (!repositoriesQuery.data && repositoriesQuery.isPending) ||
    (!connectionsQuery.data && connectionsQuery.isPending) ||
    (!scansQuery.data && scansQuery.isPending);
  const loadError =
    repositoriesQuery.error ?? connectionsQuery.error ?? scansQuery.error;
  const retryWorkspace = () => {
    void Promise.all([
      repositoriesQuery.refetch(),
      connectionsQuery.refetch(),
      scansQuery.refetch(),
    ]);
  };
  const [selectedRepositoryId, setSelectedRepositoryId] = useState<number | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [selectedRunDetail, setSelectedRunDetail] = useState<AgentRun | null>(null);
  const [requestedRunId, setRequestedRunId] = useState<number | null>(null);
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null);
  const [loadingRunId, setLoadingRunId] = useState<number | null>(null);
  const [isScanDialogOpen, setIsScanDialogOpen] = useState(false);
  const [isScanning, setIsScanning] = useState(false);
  const [scanError, setScanError] = useState("");
  const [scanNotice, setScanNotice] = useState("");

  useEffect(() => {
    setSelectedRepositoryId((current) =>
      current && repositories.some((repository) => repository.id === current)
        ? current
        : repositories[0]?.id ?? null,
    );
  }, [repositories]);

  const selectedRunQuery = useQuery({
    queryKey: queryKeys.repositoryScan(sessionId, projectId, selectedRunId ?? 0),
    queryFn: ({ signal }) =>
      getRepositoryScan(
        authenticatedFetch,
        projectId,
        selectedRunId ?? 0,
        signal,
      ),
    enabled: selectedRunId !== null && requestedRunId === selectedRunId,
    staleTime: queryTimes.repositoryScans,
  });

  useEffect(() => {
    if (selectedRunQuery.data && selectedRunQuery.data.id === selectedRunId) {
      setLoadingRunId(null);
      setSelectedRunDetail(selectedRunQuery.data);
    } else if (selectedRunQuery.error && requestedRunId === selectedRunId) {
      setLoadingRunId(null);
      setScanError(getErrorMessage(selectedRunQuery.error, "Unable to load the scan report."));
    }
  }, [requestedRunId, selectedRunId, selectedRunQuery.data, selectedRunQuery.error]);

  const selectedRepository =
    repositories.find((repository) => repository.id === selectedRepositoryId) ?? null;
  const repositoryRuns = useMemo(
    () =>
      runs
        .filter((run) => runRepositoryId(run) === selectedRepositoryId)
        .sort(
          (left, right) =>
            new Date(right.created_at).getTime() -
            new Date(left.created_at).getTime(),
        ),
    [runs, selectedRepositoryId],
  );

  useEffect(() => {
    if (!selectedRepositoryId) {
      setSelectedRunId(null);
      setRequestedRunId(null);
      setSelectedRunDetail(null);
      setSelectedFindingId(null);
      return;
    }
    setSelectedRunId((current) =>
      current && repositoryRuns.some((run) => run.id === current)
        ? current
        : repositoryRuns.find((run) => run.status === "completed")?.id ??
          repositoryRuns[0]?.id ??
          null,
    );
    setRequestedRunId(null);
    setSelectedRunDetail(null);
    setSelectedFindingId(null);
  }, [selectedRepositoryId, repositoryRuns]);

  const latestRun = repositoryRuns[0] ?? null;
  const selectedRun =
    (selectedRunDetail?.id === selectedRunId ? selectedRunDetail : null) ??
    (selectedRunQuery.data?.id === selectedRunId ? selectedRunQuery.data : null) ??
    repositoryRuns.find((run) => run.id === selectedRunId) ??
    null;
  const findings = findingsForRun(selectedRun);
  const selectedFinding =
    findings.find((finding) => finding.id === selectedFindingId) ?? null;
  const selectedSuggestion = selectedFinding
    ? suggestionsForRun(selectedRun).find(
        (suggestion) => suggestion.finding_id === selectedFinding.id,
      ) ?? null
    : null;
  const isConnected = selectedRepository
    ? connectionIsActive(selectedRepository, connections)
    : false;

  const handleRepositoryChange = (repositoryId: number) => {
    setSelectedRepositoryId(repositoryId);
    setSelectedRunId(null);
    setRequestedRunId(null);
    setSelectedRunDetail(null);
    setSelectedFindingId(null);
    setScanNotice("");
    setScanError("");
  };

  const handleSelectRun = (run: AgentRun) => {
    setSelectedRunId(run.id);
    setRequestedRunId(run.id);
    setSelectedRunDetail(null);
    setSelectedFindingId(null);
    setLoadingRunId(run.id);
  };

  const handleScan = async (llmConsent: boolean) => {
    if (!selectedRepository || !isConnected || isScanning) return;
    setIsScanning(true);
    setScanError("");
    setScanNotice("");
    try {
      const run = await createRepositoryScan(authenticatedFetch, projectId, {
        repository_id: selectedRepository.id,
        idempotency_key: newIdempotencyKey(),
        llm_consent: llmConsent,
      });
      setSelectedRunId(run.id);
      setSelectedRunDetail(run);
      setRequestedRunId(null);
      setSelectedFindingId(null);
      setScanNotice(
        run.status === "completed"
          ? "Repository scan completed. The report is ready."
          : `Scan status: ${run.status}.`,
      );
      setIsScanDialogOpen(false);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.repositoryScans(sessionId, projectId),
      });
    } catch (cause) {
      setScanError(
        cause instanceof Error ? cause.message : "Repository scan could not be completed.",
      );
      await queryClient.invalidateQueries({
        queryKey: queryKeys.repositoryScans(sessionId, projectId),
      });
    } finally {
      setIsScanning(false);
    }
  };

  const pageAnimation = reducedMotion
    ? { initial: false as const, animate: { opacity: 1 } }
    : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 } };

  return (
    <motion.section
      className="repository-health"
      aria-label="Repository Health"
      {...pageAnimation}
      transition={{ duration: 0.24, ease: "easeOut" }}
    >
      <header className="rh-page-header">
        <div className="rh-heading">
          <p className="rh-eyebrow">{projectName} / Agent Ops</p>
          <h1>Repository Health</h1>
          <p className="rh-intro">
            Understand repository structure, engineering risks and code health.
          </p>
        </div>
        <button
          className="rh-primary-button"
          type="button"
          disabled={!selectedRepository || !isConnected || isScanning}
          onClick={() => {
            setScanError("");
            setIsScanDialogOpen(true);
          }}
        >
          <FileCode2 size={17} />
          Run new scan
        </button>
      </header>

      {loadError && (
        <div className="rh-alert rh-alert--error" role="alert">
          <CircleAlert size={17} />
          <span>{getErrorMessage(loadError, "Unable to load repository health.")}</span>
          <button type="button" onClick={retryWorkspace}>
            Try again
          </button>
        </div>
      )}
      {scanNotice && (
        <div className="rh-alert rh-alert--success" role="status">
          <Check size={17} />
          <span>{scanNotice}</span>
          <button
            type="button"
            aria-label="Dismiss scan status"
            onClick={() => setScanNotice("")}
          >
            <X size={15} />
          </button>
        </div>
      )}
      {scanError && !isScanDialogOpen && (
        <div className="rh-alert rh-alert--error" role="alert">
          <CircleAlert size={17} />
          <span>{scanError}</span>
          <button type="button" onClick={() => setScanError("")}>
            Dismiss
          </button>
        </div>
      )}

      {loading ? (
        <RepositoryHealthSkeleton />
      ) : repositories.length === 0 ? (
        <EmptyRepositories onOpenIntegrations={onOpenIntegrations} />
      ) : (
        <>
          <section className="rh-repository-bar" aria-label="Repository selection">
            <div className="rh-repository-picker">
              <label htmlFor="rh-repository-select">Repository</label>
              <div className="rh-select-wrap">
                <select
                  id="rh-repository-select"
                  value={selectedRepositoryId ?? ""}
                  onChange={(event) => handleRepositoryChange(Number(event.target.value))}
                >
                  {repositories.map((repository) => (
                    <option key={repository.id} value={repository.id}>
                      {repository.repository_full_name}
                    </option>
                  ))}
                </select>
                <ChevronDown size={16} aria-hidden="true" />
              </div>
            </div>
            {selectedRepository && (
              <>
                <div className="rh-repository-facts">
                  <span className="rh-owner">{selectedRepository.owner}</span>
                  <span className="rh-fact">
                    <GitBranch size={14} />
                    {selectedRepository.default_branch || "Branch unavailable"}
                  </span>
                  <span
                    className={`rh-connection ${isConnected ? "is-connected" : "is-disconnected"}`}
                  >
                    <span aria-hidden="true" />
                    {isConnected ? "Connected" : "Integration disconnected"}
                  </span>
                </div>
                {!isConnected && (
                  <button
                    className="rh-text-button"
                    type="button"
                    onClick={onOpenIntegrations}
                  >
                    Review integration
                    <ArrowUpRight size={14} />
                  </button>
                )}
              </>
            )}
          </section>

          {!isConnected && (
            <div className="rh-alert rh-alert--notice" role="status">
              <Info size={17} />
              <span>
                This repository is linked to the project, but its GitHub connection
                is not active. Reconnect it in Integrations to run a scan.
              </span>
            </div>
          )}

          <section className="rh-last-scan" aria-label="Latest scan details">
            <div>
              <span className="rh-meta-label">Last scanned commit</span>
              <code>{shortSha(latestRun ? runCommit(latestRun) : "")}</code>
            </div>
            <div>
              <span className="rh-meta-label">Last scan</span>
              <span>{latestRun ? formatDate(latestRun.completed_at ?? latestRun.started_at) : "No scans yet"}</span>
            </div>
            <div>
              <span className="rh-meta-label">Scan status</span>
              <StatusBadge status={latestRun?.status ?? "not scanned"} />
            </div>
          </section>

          <HealthSummary run={selectedRun} />
          <RepositoryProfile run={selectedRun} />

          <section className="rh-findings-section">
            <div className="rh-section-heading">
              <div>
                <p className="rh-eyebrow">Evidence-led analysis</p>
                <h2>Findings</h2>
              </div>
              {selectedRun?.result?.analysis_method && (
                <span className="rh-analysis-method">
                  {selectedRun.result.analysis_method === "deterministic+llm"
                    ? "Deterministic + Gemini hypotheses"
                    : "Deterministic analysis"}
                </span>
              )}
            </div>
            {loadingRunId === selectedRunId ? (
              <div className="rh-panel rh-loading-report" role="status">
                <LoaderCircle size={18} />
                Loading persisted report…
              </div>
            ) : selectedRun?.status === "failed" ? (
              <div className="rh-panel rh-no-findings">
                <CircleAlert size={19} />
                <h3>This scan did not complete</h3>
                <p>{selectedRun.error_summary || "The report contains partial scan details only."}</p>
              </div>
            ) : (
              <div className="rh-findings-layout">
                <FindingsExplorer
                  findings={findings}
                  selectedFindingId={selectedFindingId}
                  reducedMotion={Boolean(reducedMotion)}
                  onSelect={setSelectedFindingId}
                  canScan={isConnected}
                  onScan={() => setIsScanDialogOpen(true)}
                />
                <FindingDetailPanel
                  finding={selectedFinding}
                  suggestion={selectedSuggestion}
                  reducedMotion={Boolean(reducedMotion)}
                  onClose={() => setSelectedFindingId(null)}
                />
              </div>
            )}
          </section>

          <ScanHistory
            runs={repositoryRuns}
            selectedRunId={selectedRunId}
            loadingRunId={loadingRunId}
            onSelect={(run) => void handleSelectRun(run)}
          />
        </>
      )}

      <ScanDialog
        open={isScanDialogOpen}
        repository={selectedRepository}
        isScanning={isScanning}
        error={scanError}
        reducedMotion={Boolean(reducedMotion)}
        onClose={() => {
          if (!isScanning) setIsScanDialogOpen(false);
        }}
        onSubmit={(consent) => void handleScan(consent)}
      />
    </motion.section>
  );
}

function RepositoryHealthSkeleton() {
  return (
    <div className="rh-skeleton-stack" aria-label="Loading repository health" aria-busy="true">
      <div className="rh-skeleton rh-skeleton--bar" />
      <div className="rh-skeleton-metrics">
        {Array.from({ length: 8 }, (_, index) => (
          <div className="rh-skeleton rh-skeleton--metric" key={index} />
        ))}
      </div>
      <div className="rh-skeleton rh-skeleton--findings" />
      <span className="rh-visually-hidden">Loading repository health…</span>
    </div>
  );
}

function EmptyRepositories({
  onOpenIntegrations,
}: {
  onOpenIntegrations: () => void;
}) {
  return (
    <section className="rh-empty-state">
      <div className="rh-empty-icon">
        <FileCode2 size={23} />
      </div>
      <p className="rh-eyebrow">Repository intelligence</p>
      <h2>Connect a project repository</h2>
      <p>
        Repository Health only scans GitHub repositories already linked to this
        project. Connect one in Integrations to begin.
      </p>
      <button className="rh-secondary-button" type="button" onClick={onOpenIntegrations}>
        Open GitHub Integrations
        <ArrowUpRight size={15} />
      </button>
    </section>
  );
}

function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase().replace(/_/g, " ");
  return (
    <span className={`rh-status rh-status--${status.toLowerCase().replace(/_/g, "-")}`}>
      {normalized}
    </span>
  );
}

function HealthSummary({ run }: { run: AgentRun | null }) {
  const result = run?.result;
  const inspected = result?.files_inspected?.length;
  const skipped = result?.files_skipped_count;
  const findings = result?.findings ?? [];
  const metrics = [
    { label: "Files inspected", value: inspected ?? "—", tone: "neutral" },
    { label: "Files skipped", value: skipped ?? "—", tone: "neutral" },
    { label: "Total findings", value: result ? findings.length : "—", tone: "neutral" },
    ...SEVERITIES.map((severity) => ({
      label: `${severity[0].toUpperCase()}${severity.slice(1)} findings`,
      value: result
        ? findings.filter((finding) => finding.severity === severity).length
        : "—",
      tone: severity,
    })),
  ];

  return (
    <section className="rh-summary-grid" aria-label="Scan summary">
      {metrics.map((metric, index) => (
        <motion.article
          className={`rh-summary-card rh-summary-card--${metric.tone}`}
          key={metric.label}
          initial={false}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: index * 0.025, duration: 0.2 }}
        >
          <span>{metric.label}</span>
          <strong>{metric.value}</strong>
        </motion.article>
      ))}
    </section>
  );
}

function RepositoryProfile({ run }: { run: AgentRun | null }) {
  const inventory = run?.result?.inventory;
  if (!inventory) return null;
  const languages = Object.keys(inventory.languages);
  const layers = Object.entries(inventory.architecture_layers).filter(
    ([, paths]) => paths.length > 0,
  );
  return (
    <section className="rh-profile rh-panel" aria-label="Repository profile">
      <div className="rh-profile-heading">
        <div>
          <p className="rh-eyebrow">Repository profile</p>
          <h2>Observed structure</h2>
        </div>
        <span>
          {run.result?.analysis_method === "deterministic+llm"
            ? "Inventory is deterministic; findings may include Gemini hypotheses."
            : "Deterministic inventory"}
        </span>
      </div>
      <div className="rh-profile-columns">
        <div>
          <span className="rh-meta-label">Languages</span>
          <p>{languages.length ? languages.join(", ") : "No language indicators observed"}</p>
        </div>
        <div>
          <span className="rh-meta-label">Frameworks</span>
          <p>{inventory.frameworks.length ? inventory.frameworks.join(", ") : "None identified"}</p>
        </div>
        <div>
          <span className="rh-meta-label">Layers observed</span>
          <p>{layers.length ? layers.map(([name]) => name.replace("_", " ")).join(", ") : "No common layers observed"}</p>
        </div>
        <div>
          <span className="rh-meta-label">Tests inspected</span>
          <p>{inventory.test_files.length}</p>
        </div>
      </div>
      <div className="rh-profile-paths">
        <div>
          <span className="rh-meta-label">Entrypoints</span>
          <p>
            {inventory.entry_points.length
              ? inventory.entry_points.slice(0, 4).join(", ")
              : "None observed"}
          </p>
        </div>
        <div>
          <span className="rh-meta-label">Dependency manifests</span>
          <p>
            {inventory.dependency_manifests.length
              ? inventory.dependency_manifests.slice(0, 4).join(", ")
              : "None observed"}
          </p>
        </div>
        <div>
          <span className="rh-meta-label">Directory structure</span>
          <p>
            {inventory.directory_structure.length
              ? inventory.directory_structure.slice(0, 6).join(" / ")
              : "No directories observed"}
          </p>
        </div>
      </div>
    </section>
  );
}

type FindingFilters = {
  query: string;
  severity: FindingSeverity | "all";
  category: FindingCategory | "all";
  sort: "severity" | "confidence";
};

function FindingsExplorer({
  findings,
  selectedFindingId,
  reducedMotion,
  canScan,
  onSelect,
  onScan,
}: {
  findings: EngineeringFinding[];
  selectedFindingId: string | null;
  reducedMotion: boolean;
  canScan: boolean;
  onSelect: (id: string) => void;
  onScan: () => void;
}) {
  const [filters, setFilters] = useState<FindingFilters>({
    query: "",
    severity: "all",
    category: "all",
    sort: "severity",
  });
  const filteredFindings = useMemo(() => {
    const query = filters.query.trim().toLowerCase();
    return findings
      .filter((finding) => {
        const matchesQuery =
          !query ||
          finding.title.toLowerCase().includes(query) ||
          finding.affected_file.toLowerCase().includes(query);
        return (
          matchesQuery &&
          (filters.severity === "all" || finding.severity === filters.severity) &&
          (filters.category === "all" || finding.category === filters.category)
        );
      })
      .sort((left, right) =>
        filters.sort === "confidence"
          ? right.confidence - left.confidence
          : SEVERITY_RANK[left.severity] - SEVERITY_RANK[right.severity] ||
            right.confidence - left.confidence,
      );
  }, [findings, filters]);
  const hasFilters =
    filters.query.length > 0 ||
    filters.severity !== "all" ||
    filters.category !== "all" ||
    filters.sort !== "severity";

  const clearFilters = () =>
    setFilters({ query: "", severity: "all", category: "all", sort: "severity" });

  return (
    <section className="rh-finding-list rh-panel" aria-label="Engineering findings">
      <div className="rh-finding-toolbar">
        <label className="rh-search">
          <Search size={16} aria-hidden="true" />
          <input
            value={filters.query}
            onChange={(event) =>
              setFilters((current) => ({ ...current, query: event.target.value }))
            }
            placeholder="Search title or file"
            aria-label="Search findings by title or affected file"
          />
        </label>
        <label className="rh-filter-control">
          <span className="rh-visually-hidden">Filter by severity</span>
          <select
            value={filters.severity}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                severity: event.target.value as FindingFilters["severity"],
              }))
            }
          >
            <option value="all">All severities</option>
            {SEVERITIES.map((severity) => (
              <option value={severity} key={severity}>
                {severity[0].toUpperCase() + severity.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <label className="rh-filter-control">
          <span className="rh-visually-hidden">Filter by category</span>
          <select
            value={filters.category}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                category: event.target.value as FindingFilters["category"],
              }))
            }
          >
            <option value="all">All categories</option>
            {CATEGORIES.map((category) => (
              <option value={category} key={category}>
                {category[0].toUpperCase() + category.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <label className="rh-filter-control rh-sort-control">
          <span className="rh-visually-hidden">Sort findings</span>
          <select
            value={filters.sort}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                sort: event.target.value as FindingFilters["sort"],
              }))
            }
          >
            <option value="severity">Sort: severity</option>
            <option value="confidence">Sort: confidence</option>
          </select>
        </label>
      </div>
      <div className="rh-list-meta">
        <span aria-live="polite" aria-atomic="true">
          {filteredFindings.length} of {findings.length} findings
        </span>
        {hasFilters && (
          <button type="button" className="rh-clear-filters" onClick={clearFilters}>
            <FilterX size={14} />
            Clear filters
          </button>
        )}
      </div>
      {findings.length === 0 ? (
        <div className="rh-empty-findings">
          <ShieldAlert size={21} />
          <h3>No findings in this report</h3>
          <p>Run a scan to inspect the linked repository and build an evidence-backed report.</p>
          <button
            type="button"
            className="rh-inline-action"
            disabled={!canScan}
            onClick={onScan}
          >
            Run a scan
            <ArrowUpRight size={14} />
          </button>
        </div>
      ) : filteredFindings.length === 0 ? (
        <div className="rh-empty-findings rh-empty-findings--compact">
          <p>No findings match these filters.</p>
          <button type="button" className="rh-inline-action" onClick={clearFilters}>
            Clear filters
          </button>
        </div>
      ) : (
        <ul className="rh-findings-list">
          <AnimatePresence initial={false}>
            {filteredFindings.map((finding) => (
              <motion.li
                key={finding.id}
                initial={reducedMotion ? false : { opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={reducedMotion ? undefined : { opacity: 0, height: 0 }}
                transition={{ duration: reducedMotion ? 0 : 0.16 }}
              >
                <button
                  className={`rh-finding-row ${selectedFindingId === finding.id ? "is-selected" : ""}`}
                  type="button"
                  aria-expanded={selectedFindingId === finding.id}
                  onClick={() => onSelect(finding.id)}
                >
                  <span className={`rh-severity-dot rh-severity-dot--${finding.severity}`} />
                  <span className="rh-finding-copy">
                    <span className="rh-finding-title">{finding.title}</span>
                    <span className="rh-finding-file">
                      <code>{finding.affected_file}</code>
                      <span>
                        L{finding.start_line}
                        {finding.end_line !== finding.start_line &&
                          `–L${finding.end_line}`}
                      </span>
                    </span>
                  </span>
                  <span className="rh-finding-tags">
                    <StatusBadge status={finding.severity} />
                    <span className="rh-category-tag">{finding.category}</span>
                    <span className="rh-confidence">
                      {Math.round(finding.confidence * 100)}%
                    </span>
                    <span className="rh-method-tag">
                      {finding.analysis_method === "llm_hypothesis"
                        ? "Gemini"
                        : "Deterministic"}
                    </span>
                  </span>
                </button>
              </motion.li>
            ))}
          </AnimatePresence>
        </ul>
      )}
    </section>
  );
}

function FindingDetailPanel({
  finding,
  suggestion,
  reducedMotion,
  onClose,
}: {
  finding: EngineeringFinding | null;
  suggestion: RemediationSuggestion | null;
  reducedMotion: boolean;
  onClose: () => void;
}) {
  return (
    <AnimatePresence mode="wait">
      {finding ? (
        <motion.aside
          key={finding.id}
          className="rh-detail-panel rh-panel"
          role="region"
          aria-label={`Finding details: ${finding.title}`}
          initial={reducedMotion ? false : { opacity: 0, x: 10 }}
          animate={{ opacity: 1, x: 0 }}
          exit={reducedMotion ? undefined : { opacity: 0, x: 10 }}
          transition={{ duration: reducedMotion ? 0 : 0.18 }}
        >
          <div className="rh-detail-heading">
            <div>
              <span className={`rh-severity-label rh-severity-label--${finding.severity}`}>
                {finding.severity}
              </span>
              <h3>{finding.title}</h3>
            </div>
            <button type="button" onClick={onClose} aria-label="Close finding details">
              <X size={17} />
            </button>
          </div>
          <div className="rh-detail-meta">
            <span>{finding.category}</span>
            <span>
              {finding.analysis_method === "llm_hypothesis"
                ? "Gemini hypothesis"
                : "Deterministic observation"}
            </span>
            <span>{Math.round(finding.confidence * 100)}% confidence</span>
          </div>
          <section className="rh-detail-section">
            <h4>Explanation</h4>
            <p>{finding.explanation}</p>
          </section>
          <section className="rh-evidence-block">
            <div className="rh-evidence-heading">
              <h4>Source evidence</h4>
              <a href={finding.source_url} target="_blank" rel="noreferrer">
                Open source
                <ArrowUpRight size={13} />
              </a>
            </div>
            <div className="rh-code-location">
              <code>{finding.affected_file}</code>
              <span>
                L{finding.start_line}
                {finding.end_line !== finding.start_line && `–L${finding.end_line}`}
              </span>
            </div>
            <pre>
              <code>{finding.evidence_excerpt}</code>
            </pre>
            <p>Evidence excerpt from the scanned commit; explanations are shown separately.</p>
          </section>
          <section className="rh-detail-section">
            <h4>Recommendation</h4>
            <p>{finding.recommendation}</p>
          </section>
          {suggestion && (
            <section className="rh-proposal">
              <div className="rh-proposal-status">
                <Info size={15} />
                Proposal only · human approval required
              </div>
              <h4>Suggested change</h4>
              <p>{suggestion.proposed_change}</p>
              <h4>Suggested regression test</h4>
              <p>{suggestion.suggested_regression_test}</p>
              {suggestion.potential_risks.length > 0 && (
                <>
                  <h4>Potential risks</h4>
                  <ul>
                    {suggestion.potential_risks.map((risk, index) => (
                      <li key={`${finding.id}-risk-${index}`}>{risk}</li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          )}
        </motion.aside>
      ) : (
        <motion.aside
          key="detail-empty"
          className="rh-detail-placeholder rh-panel"
          initial={false}
          animate={{ opacity: 1 }}
        >
          <div>
            <FileCode2 size={20} />
            <h3>Select a finding</h3>
            <p>Evidence, context and recommendations will appear here.</p>
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}

function ScanHistory({
  runs,
  selectedRunId,
  loadingRunId,
  onSelect,
}: {
  runs: AgentRun[];
  selectedRunId: number | null;
  loadingRunId: number | null;
  onSelect: (run: AgentRun) => void;
}) {
  return (
    <section className="rh-history-section">
      <div className="rh-section-heading">
        <div>
          <p className="rh-eyebrow">Previous runs</p>
          <h2>Scan history</h2>
        </div>
        <span>{runs.length} {runs.length === 1 ? "scan" : "scans"}</span>
      </div>
      <div className="rh-history-list rh-panel">
        {runs.length === 0 ? (
          <div className="rh-history-empty">
            <History size={18} />
            <p>No scans yet. Start a repository scan to create the first report.</p>
          </div>
        ) : (
          runs.map((run) => {
            const count = run.result?.findings?.length;
            const selected = run.id === selectedRunId;
            return (
              <button
                type="button"
                className={`rh-history-row ${selected ? "is-selected" : ""}`}
                key={run.id}
                aria-current={selected ? "true" : undefined}
                onClick={() => onSelect(run)}
              >
                <span className="rh-history-repo">
                  <strong>{runRepositoryName(run)}</strong>
                  <small>
                    <GitBranch size={12} />
                    {runBranch(run) || "Branch unavailable"}
                    <span className="rh-history-sha">{shortSha(runCommit(run))}</span>
                  </small>
                </span>
                <span className="rh-history-date">
                  <Clock3 size={13} />
                  {formatDate(run.started_at ?? run.created_at)}
                </span>
                <span className="rh-history-count">
                  {count === undefined ? "—" : `${count} findings`}
                  <small>Requester #{run.requested_by}</small>
                </span>
                <StatusBadge status={run.status} />
                {loadingRunId === run.id && (
                  <LoaderCircle className="rh-history-loader" size={15} />
                )}
              </button>
            );
          })
        )}
      </div>
    </section>
  );
}

function ScanDialog({
  open,
  repository,
  isScanning,
  error,
  reducedMotion,
  onClose,
  onSubmit,
}: {
  open: boolean;
  repository: LinkedRepository | null;
  isScanning: boolean;
  error: string;
  reducedMotion: boolean;
  onClose: () => void;
  onSubmit: (llmConsent: boolean) => void;
}) {
  const [llmConsent, setLlmConsent] = useState(false);
  const panelRef = useRef<HTMLElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const closeHandlerRef = useRef(onClose);
  closeHandlerRef.current = onClose;

  useEffect(() => {
    if (!open) {
      setLlmConsent(false);
      return;
    }
    const previousFocus = document.activeElement as HTMLElement | null;
    closeButtonRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isScanning) {
        closeHandlerRef.current();
        return;
      }
      if (event.key !== "Tab" || !panelRef.current) return;
      const focusable = Array.from(
        panelRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), a[href], select:not([disabled]), textarea:not([disabled])',
        ),
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previousFocus?.focus();
    };
  }, [open, isScanning]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="rh-dialog-backdrop"
          role="presentation"
          initial={reducedMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={reducedMotion ? undefined : { opacity: 0 }}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget && !isScanning) onClose();
          }}
        >
          <motion.section
            ref={panelRef}
            className="rh-scan-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="rh-scan-dialog-title"
            initial={reducedMotion ? false : { opacity: 0, y: 12, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reducedMotion ? undefined : { opacity: 0, y: 8, scale: 0.99 }}
            transition={{ duration: reducedMotion ? 0 : 0.18 }}
          >
            <header>
              <div>
                <p className="rh-eyebrow">Repository intelligence</p>
                <h2 id="rh-scan-dialog-title">Run a new scan</h2>
              </div>
              <button
                type="button"
                ref={closeButtonRef}
                onClick={onClose}
                disabled={isScanning}
                aria-label="Close scan dialog"
              >
                <X size={18} />
              </button>
            </header>
            <div className="rh-scan-target">
              <GitBranch size={16} />
              <span>{repository?.repository_full_name ?? "No repository selected"}</span>
              <small>{repository?.default_branch ?? "Branch unavailable"}</small>
            </div>
            <p className="rh-dialog-copy">
              Pagetrail will inspect the linked repository and save a structured
              report. Source code is not executed.
            </p>
            <label className="rh-consent-option">
              <input
                type="checkbox"
                checked={llmConsent}
                disabled={isScanning}
                onChange={(event) => setLlmConsent(event.target.checked)}
              />
              <span className="rh-checkbox-mark" aria-hidden="true">
                <Check size={13} />
              </span>
              <span>
                <strong>
                  Allow Gemini to analyse selected, redacted repository excerpts
                  for deeper engineering insights.
                </strong>
                <small>
                  When enabled, selected, redacted source excerpts are sent to the
                  configured external model provider. Leave unchecked for
                  deterministic local analysis.
                </small>
              </span>
            </label>
            {error && (
              <div className="rh-dialog-error" role="alert">
                <CircleAlert size={16} />
                {error}
              </div>
            )}
            {isScanning && (
              <div className="rh-scan-progress" role="status" aria-live="polite">
                <LoaderCircle size={16} />
                <span>Inspecting the authorized repository snapshot…</span>
              </div>
            )}
            <footer>
              <button
                className="rh-secondary-button"
                type="button"
                onClick={onClose}
                disabled={isScanning}
              >
                Cancel
              </button>
              <button
                className="rh-primary-button"
                type="button"
                disabled={!repository || isScanning}
                onClick={() => onSubmit(llmConsent)}
              >
                {isScanning ? (
                  <>
                    <LoaderCircle size={16} />
                    Scanning…
                  </>
                ) : (
                  <>
                    <FileCode2 size={16} />
                    Start scan
                  </>
                )}
              </button>
            </footer>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
