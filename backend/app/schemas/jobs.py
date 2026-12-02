from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.audit import AgentToolCallTraceItem
from app.schemas.promotions import AuditLogEntry

JobStatus = Literal["pending", "running", "succeeded", "retrying", "failed", "dead_lettered"]
JobType = Literal[
    "promotion_schedule",
    "promotion_activate",
    "promotion_complete",
    "refund_execute",
    "price_change_execute",
]
JobTab = Literal["all", "needs_attention", "completed"]


class JobStateDiffItem(BaseModel):
    label: str
    snapshot_value: str
    actual_value: str


class JobNoteCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    note: str = Field(min_length=2, max_length=500)


class JobSummary(BaseModel):
    id: int
    job_no: str
    job_type: JobType
    status: JobStatus
    current_stage: str = ""
    resource_type: str
    resource_id: int
    resource_no: str
    resource_name: str
    resource_version: int
    attempts: int
    max_attempts: int
    available_at: datetime
    last_error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class JobDetail(JobSummary):
    idempotency_key: str
    trace_id: str | None = None
    payload: dict[str, Any]
    result_json: dict[str, Any] | None = None
    resource_status: str | None = None
    can_retry: bool = False
    retry_hint: str | None = None
    audit_logs: list[AuditLogEntry]
    tool_calls: list[AgentToolCallTraceItem] = Field(default_factory=list)
    state_diff: list[JobStateDiffItem] = Field(default_factory=list)
    manual_notes: list[AuditLogEntry] = Field(default_factory=list)


class JobRetryResponse(BaseModel):
    job: JobDetail
    message: str
