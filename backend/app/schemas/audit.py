from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AuditRecordItem(BaseModel):
    id: int
    action: str
    resource_type: str
    resource_id: int
    actor_id: int
    actor_name: str
    shop_id: int
    shop_name: str
    trace_id: str | None = None
    before_json: dict[str, Any] | None = None
    after_json: dict[str, Any] | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime


class AuditListResponse(BaseModel):
    items: list[AuditRecordItem]
    total: int


class AgentToolCallTraceItem(BaseModel):
    id: int
    tool_name: str
    status: str
    duration_ms: int | None = None
    error: str | None = None
    response_summary: dict[str, Any] | None = None
    created_at: datetime


class AgentTaskTraceItem(BaseModel):
    task_id: int
    session_id: int
    task_no: str
    task_type: str
    status: str
    actor_id: int
    actor_name: str
    llm_provider: str | None = None
    model_name: str | None = None
    trace_id: str | None = None
    user_message: str
    total_duration_ms: int
    tool_calls: list[AgentToolCallTraceItem] = Field(default_factory=list)
    created_at: datetime


class AgentTraceListResponse(BaseModel):
    items: list[AgentTaskTraceItem]
    total: int


class FlatCallRecordItem(BaseModel):
    call_id: str
    task_id: int
    task_no: str
    call_type: Literal["model", "tool"]
    purpose: str
    target: str
    status: str
    duration_ms: int
    error: str | None = None
    summary: str
    trace_id: str | None = None
    created_at: datetime


class FlatCallListResponse(BaseModel):
    items: list[FlatCallRecordItem]
    total: int


class FlatCallImpactStep(BaseModel):
    title: str
    detail: str
    status: Literal["done", "failed", "blocked"]


class FlatCallDetailResponse(FlatCallRecordItem):
    shop_name: str
    actor_name: str
    task_type: str
    task_status: str
    user_message: str
    llm_provider: str | None = None
    model_name: str | None = None
    impact_steps: list[FlatCallImpactStep] = Field(default_factory=list)
    advice: str
