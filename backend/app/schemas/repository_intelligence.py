from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


FindingCategory = Literal[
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
]
FindingSeverity = Literal["critical", "high", "medium", "low", "info"]
AnalysisMethod = Literal["deterministic", "llm_hypothesis"]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EngineeringFinding(ContractModel):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=240)
    category: FindingCategory
    severity: FindingSeverity
    explanation: str = Field(min_length=1, max_length=4000)
    affected_file: str = Field(min_length=1, max_length=1024)
    start_line: int = Field(gt=0)
    end_line: int = Field(gt=0)
    evidence_excerpt: str = Field(min_length=1, max_length=1200)
    source_url: str = Field(min_length=1, max_length=2048)
    confidence: float = Field(ge=0, le=1)
    recommendation: str = Field(min_length=1, max_length=2000)
    analysis_method: AnalysisMethod

    @model_validator(mode="after")
    def line_range_is_valid(self):
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line")
        return self


class EvidenceReference(ContractModel):
    repository: str = Field(min_length=1, max_length=255)
    commit_sha: str = Field(min_length=7, max_length=64)
    file_path: str = Field(min_length=1, max_length=1024)
    line_start: int = Field(gt=0)
    line_end: int = Field(gt=0)
    evidence_excerpt: str = Field(min_length=1, max_length=1200)
    source_url: str = Field(min_length=1, max_length=2048)

    @model_validator(mode="after")
    def line_range_is_valid(self):
        if self.line_end < self.line_start:
            raise ValueError("line_end must be greater than or equal to line_start")
        return self


class RemediationSuggestion(ContractModel):
    finding_id: str = Field(min_length=1, max_length=100)
    proposed_change: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(min_length=1, max_length=4000)
    affected_files: list[str] = Field(min_length=1, max_length=20)
    suggested_regression_test: str = Field(min_length=1, max_length=2000)
    potential_risks: list[str] = Field(default_factory=list, max_length=20)
    requires_human_approval: Literal[True] = True


class RepositoryScanRequest(ContractModel):
    repository_id: int = Field(gt=0)
    llm_consent: bool = False
    idempotency_key: str = Field(min_length=8, max_length=255)


class FileSkip(ContractModel):
    path: str = Field(min_length=1, max_length=1024)
    reason: str = Field(min_length=1, max_length=120)


class RepositoryInventory(ContractModel):
    languages: dict[str, int] = Field(default_factory=dict)
    primary_language: str | None = None
    frameworks: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)
    dependency_manifests: list[str] = Field(default_factory=list)
    architecture_layers: dict[str, list[str]] = Field(default_factory=dict)
    configuration_files: list[str] = Field(default_factory=list)
    test_files: list[str] = Field(default_factory=list)
    directory_structure: list[str] = Field(default_factory=list)
    structural_observations: list[str] = Field(default_factory=list)


class RepositoryScanReport(ContractModel):
    repository_id: int
    repository: str
    repository_url: str
    default_branch: str
    commit_sha: str
    analysis_method: Literal["deterministic", "deterministic+llm"]
    model: str | None = None
    files_inspected: list[str] = Field(max_length=40)
    files_skipped: list[FileSkip] = Field(max_length=200)
    files_skipped_count: int = Field(ge=0)
    total_retrieved_bytes: int = Field(ge=0, le=512_000)
    inventory: RepositoryInventory
    findings: list[EngineeringFinding] = Field(max_length=100)
    evidence: list[EvidenceReference] = Field(max_length=100)
    remediation_suggestions: list[RemediationSuggestion] = Field(max_length=100)
    limitations: list[str] = Field(default_factory=list, max_length=50)


class AgentRunResponse(ContractModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    project_id: int
    requested_by: int
    goal: str
    status: str
    execution_plan: dict | None
    result: dict | None
    error_summary: str | None
    idempotency_key: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class AgentRunListResponse(ContractModel):
    items: list[AgentRunResponse]
    limit: int
    offset: int
