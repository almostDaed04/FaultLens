"""Pydantic v2 request and response schemas for FaultLens API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Role = Literal["admin", "reviewer", "viewer"]
Severity = Literal["critical", "high", "medium", "low"]
PublicStatus = Literal[
    "detected",
    "investigating",
    "reproducing",
    "verifying",
    "awaiting_review",
    "resolved",
    "needs_review",
]
Verdict = Literal["unverified", "needs_review", "verified_for_fixture"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Checkout(Input):
    scenario: Literal["retry", "timeout", "schema"]
    auto_investigate: bool = True


class RepositoryRef(Input):
    owner: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    commit_sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class AlertIncidentCreate(Input):
    source: Literal["alert"] = "alert"
    service: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    severity: Severity = "high"
    environment: Annotated[str, StringConstraints(min_length=1, max_length=64)] = "production"
    summary: Annotated[str, StringConstraints(min_length=4, max_length=240)]
    description: Annotated[str, StringConstraints(min_length=4, max_length=4000)]
    trace_id: Annotated[str, StringConstraints(min_length=4, max_length=128)] = ""
    fingerprint: Annotated[str, StringConstraints(min_length=1, max_length=256)] | None = None
    repository: RepositoryRef
    auto_investigate: bool = True


class Start(Input):
    repository_revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class Review(Input):
    decision: Literal["approve", "reject"]
    diff_digest: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    comment: Annotated[str, StringConstraints(min_length=8, max_length=2000)]


class RegisterUser(Input):
    email: Annotated[str, StringConstraints(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]
    tenant_name: Annotated[str, StringConstraints(min_length=2, max_length=100)] = "Default Workspace"
    role: Role = "reviewer"


class LoginRequest(Input):
    email: Annotated[str, StringConstraints(min_length=5, max_length=254)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class ForgotPasswordRequest(Input):
    email: Annotated[str, StringConstraints(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class ResetPasswordRequest(Input):
    token: Annotated[str, StringConstraints(min_length=16, max_length=256)]
    new_password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class ChangePasswordRequest(Input):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    new_password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class CreateApiKey(Input):
    name: Annotated[str, StringConstraints(min_length=2, max_length=100)]
    role: Role = "reviewer"


class RegisterRepository(Input):
    owner: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    local_path: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    default_branch: Annotated[str, StringConstraints(min_length=1, max_length=100)] = "main"
    allowed_paths: list[Annotated[str, StringConstraints(min_length=1, max_length=260)]] = Field(
        default_factory=list, max_length=200
    )


class StructuredLogEntry(Input):
    trace_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    span_id: str = ""
    service: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    level: Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL"] = "INFO"
    event: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    observed_at: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class LogIngestBatch(BaseModel):
    model_config = ConfigDict(extra="allow")
    logs: list[StructuredLogEntry] | None = None
    resourceLogs: list[dict[str, Any]] | None = None


class StructuredSpanEntry(Input):
    id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    trace_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    parent_id: str = ""
    service: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    depth: int = Field(default=0, ge=0, le=32)
    offset_ms: float = Field(default=0.0, ge=0.0)
    duration_ms: float = Field(default=0.0, ge=0.0)
    status: Literal["ok", "error"] = "ok"
    http_status: int | None = None
    observed_at: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class TraceIngestBatch(BaseModel):
    model_config = ConfigDict(extra="allow")
    spans: list[StructuredSpanEntry] | None = None
    resourceSpans: list[dict[str, Any]] | None = None

