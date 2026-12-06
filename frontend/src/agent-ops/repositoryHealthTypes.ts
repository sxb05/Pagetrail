export type FindingSeverity = "critical" | "high" | "medium" | "low" | "info";
export type FindingCategory =
  | "architecture"
  | "security"
  | "authentication"
  | "authorization"
  | "database"
  | "performance"
  | "dependencies"
  | "maintainability"
  | "configuration"
  | "testing";
export type FindingAnalysisMethod = "deterministic" | "llm_hypothesis";

export type EngineeringFinding = {
  id: string;
  title: string;
  category: FindingCategory;
  severity: FindingSeverity;
  explanation: string;
  affected_file: string;
  start_line: number;
  end_line: number;
  evidence_excerpt: string;
  source_url: string;
  confidence: number;
  recommendation: string;
  analysis_method: FindingAnalysisMethod;
};

export type EvidenceReference = {
  repository: string;
  commit_sha: string;
  file_path: string;
  line_start: number;
  line_end: number;
  evidence_excerpt: string;
  source_url: string;
};

export type RemediationSuggestion = {
  finding_id: string;
  proposed_change: string;
  rationale: string;
  affected_files: string[];
  suggested_regression_test: string;
  potential_risks: string[];
  requires_human_approval: true;
};

export type RepositoryScanResult = {
  partial?: boolean;
  repository_id?: number;
  repository?: string;
  repository_url?: string;
  default_branch?: string;
  commit_sha?: string;
  analysis_method?: "deterministic" | "deterministic+llm";
  model?: string | null;
  files_inspected?: string[];
  files_skipped?: Array<{ path: string; reason: string }>;
  files_skipped_count?: number;
  total_retrieved_bytes?: number;
  findings?: EngineeringFinding[];
  evidence?: EvidenceReference[];
  remediation_suggestions?: RemediationSuggestion[];
  limitations?: string[];
  inventory?: {
    languages: Record<string, number>;
    primary_language: string | null;
    frameworks: string[];
    entry_points: string[];
    dependency_manifests: string[];
    architecture_layers: Record<string, string[]>;
    configuration_files: string[];
    test_files: string[];
    directory_structure: string[];
    structural_observations: string[];
  };
};

export type AgentRun = {
  id: number;
  project_id: number;
  requested_by: number;
  goal: string;
  status: string;
  execution_plan: Record<string, unknown> | null;
  result: RepositoryScanResult | null;
  error_summary: string | null;
  idempotency_key: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
};

export type AgentRunList = {
  items: AgentRun[];
  limit: number;
  offset: number;
};

export type LinkedRepository = {
  id: number;
  integration_connection_id: number;
  project_id: number;
  github_repository_id: number;
  repository_full_name: string;
  owner: string;
  name: string;
  default_branch: string | null;
  is_active: boolean;
  sync_status: string;
  last_successful_sync_at: string | null;
};

export type GitHubConnection = {
  id: number;
  connection_status: string;
};

export type RepositoryScanRequest = {
  repository_id: number;
  idempotency_key: string;
  llm_consent: boolean;
};
