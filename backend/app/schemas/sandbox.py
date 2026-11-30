from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FaultScenario = Literal[
    "worker_transient_error",
    "worker_non_retryable_error",
    "rerank_timeout",
]
ClockAction = Literal["set", "advance", "reset"]


class SandboxFaultRuleItem(BaseModel):
    id: int
    shop_id: int | None = None
    scenario: FaultScenario
    target_job_no: str | None = None
    target_resource_type: str | None = None
    remaining_hits: int
    enabled: bool
    created_at: datetime
    updated_at: datetime


class SandboxFaultCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    scenario: FaultScenario
    shop_id: int | None = Field(default=None, gt=0)
    target_job_no: str | None = Field(default=None, max_length=32)
    target_resource_type: str | None = Field(default=None, max_length=40)
    remaining_hits: int = Field(default=1, ge=-1, le=20)


class SandboxClockUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    action: ClockAction
    business_date: date | None = None
    advance_days: int | None = Field(default=None, ge=1, le=60)


class SandboxOperationLogItem(BaseModel):
    id: int
    action: str
    actor_name: str
    summary: str
    trace_id: str | None = None
    created_at: datetime


class SandboxSampleStats(BaseModel):
    shops: int
    skus: int
    orders: int
    promotions: int
    approvals: int
    jobs: int
    knowledge_docs: int


class SandboxStatusResponse(BaseModel):
    sandbox_mode: bool
    environment_label: str
    business_date: date
    default_business_date: date
    timezone: str
    stats: SandboxSampleStats
    fault_rules: list[SandboxFaultRuleItem]
    recent_operations: list[SandboxOperationLogItem]


class SandboxSeedResponse(BaseModel):
    status: SandboxStatusResponse
    seeded: dict[str, object]
    message: str
