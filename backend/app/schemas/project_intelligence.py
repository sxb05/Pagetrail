from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ProjectDecisionConfirmRequest(BaseModel):
    category: str = Field(default="decision", min_length=1, max_length=64)
    statement: str = Field(min_length=1, max_length=2_000)
    evidence_ref: str | None = Field(default=None, max_length=500)


class WorkProfileUpdateRequest(BaseModel):
    responsibilities: list[str] = Field(default_factory=list, max_length=25)
    github_handle: str | None = Field(default=None, max_length=100)


class MeetingItemReviewRequest(BaseModel):
    review_status: Literal["candidate", "confirmed", "dismissed"]


class OperationProposalRequest(BaseModel):
    action_type: str = Field(min_length=1, max_length=100)
    action_payload: dict[str, Any] = Field(default_factory=dict)
    goal: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=255)
    expires_in_hours: int = Field(default=24, ge=1, le=168)


class OperationDecisionRequest(BaseModel):
    approve: bool
    decision_note: str | None = Field(default=None, max_length=1_000)

