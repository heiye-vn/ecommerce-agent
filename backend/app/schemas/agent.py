import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.knowledge import KnowledgeCitationItem
from app.schemas.orders import SkuSales
from app.schemas.price_changes import PriceChangeSubmitResponse
from app.schemas.promotions import PromotionSubmitResponse
from app.schemas.refunds import RefundSubmitResponse

SKU_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])SKU-[A-Za-z0-9][A-Za-z0-9_-]{0,59}(?![A-Za-z0-9_-])",
    re.IGNORECASE | re.ASCII,
)
ORDER_NO_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:ORD|DEMO)-[A-Za-z0-9][A-Za-z0-9_-]{0,59}(?![A-Za-z0-9_-])",
    re.IGNORECASE | re.ASCII,
)


class PromotionContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop_id: int = Field(gt=0, le=2_147_483_647)
    sku_code: str = Field(pattern=r"^SKU-[A-Z0-9][A-Z0-9_-]*$", max_length=64)
    discount: Decimal = Field(gt=0, lt=10, max_digits=8, decimal_places=6)
    duration_days: int = Field(ge=1, le=3_652_058)


class PendingPromotionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_key: str = Field(min_length=8, max_length=64)
    shop_id: int = Field(gt=0, le=2_147_483_647)
    sku_code: str = Field(pattern=r"^SKU-[A-Z0-9][A-Z0-9_-]*$", max_length=64)
    discount: Decimal = Field(gt=0, lt=10, max_digits=8, decimal_places=4)
    start_date: date
    duration_days: int = Field(ge=1, le=365)
    name: str | None = Field(default=None, max_length=160)


class PromotionPreview(BaseModel):
    sku_code: str
    original_price: Decimal
    cost_price: Decimal | None = None
    promotion_price: Decimal
    below_cost: bool = False
    risk_warnings: list[str] = Field(default_factory=list)
    discount: Decimal
    duration_days: int
    available_qty: int | None
    minimum_qty: int
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str = "Asia/Shanghai"
    conflict_check: Literal["clear", "conflict", "unavailable"] = "clear"
    conflicting_promotions: list[str] = Field(default_factory=list)
    plan_key: str | None = None


class RefundContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop_id: int = Field(gt=0, le=2_147_483_647)
    order_id: int = Field(gt=0, le=2_147_483_647)
    order_no: str = Field(max_length=64)
    amount: Decimal | None = None
    reason: str | None = Field(default=None, max_length=500)


class PendingRefundPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_key: str = Field(min_length=8, max_length=64)
    shop_id: int = Field(gt=0, le=2_147_483_647)
    order_id: int = Field(gt=0, le=2_147_483_647)
    order_no: str = Field(max_length=64)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=2, max_length=500)


class RefundPreview(BaseModel):
    order_id: int
    order_no: str
    order_status: str
    paid_amount: Decimal
    refunded_amount: Decimal
    in_flight_amount: Decimal
    refundable_amount: Decimal
    proposed_amount: Decimal
    reason: str
    projected_order_status: str
    eligible: bool
    block_reason: str | None = None
    plan_key: str | None = None


class OrderDiagnosticItem(BaseModel):
    order_id: int
    order_no: str
    status: str
    fulfillment_status: str
    exception_type: str | None = None
    exception_note: str | None = None
    paid_amount: Decimal
    refunded_amount: Decimal
    refundable_amount: Decimal
    can_refund: bool
    refund_block_reason: str | None = None
    sku_codes: list[str] = Field(default_factory=list)


class OrderQueryResult(BaseModel):
    mode: Literal["detail", "exception_list"]
    items: list[OrderDiagnosticItem]


class PriceChangeContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop_id: int = Field(gt=0, le=2_147_483_647)
    sku_id: int = Field(gt=0, le=2_147_483_647)
    sku_code: str = Field(pattern=r"^SKU-[A-Z0-9][A-Z0-9_-]*$", max_length=64)
    target_price: Decimal | None = None
    reason: str | None = Field(default=None, max_length=500)


class PendingPriceChangePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_key: str = Field(min_length=8, max_length=64)
    shop_id: int = Field(gt=0, le=2_147_483_647)
    sku_id: int = Field(gt=0, le=2_147_483_647)
    sku_code: str = Field(pattern=r"^SKU-[A-Z0-9][A-Z0-9_-]*$", max_length=64)
    new_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=2, max_length=500)


class PriceChangePreview(BaseModel):
    sku_id: int
    sku_code: str
    product_name: str
    sku_status: str
    current_price: Decimal
    cost_price: Decimal
    proposed_price: Decimal
    change_amount: Decimal
    change_pct: Decimal
    reason: str
    last_old_price: Decimal | None = None
    last_new_price: Decimal | None = None
    last_changed_at: datetime | None = None
    eligible: bool
    block_reason: str | None = None
    plan_key: str | None = None


class KnowledgeQaResult(BaseModel):
    citations: list[KnowledgeCitationItem] = Field(default_factory=list)
    vector_candidates: int = 0
    lexical_candidates: int = 0
    vector_degraded: bool = False
    rerank_degraded: bool = False
    embedding_model: str | None = None
    rerank_model: str | None = None
    isolation_notice: str = "本回答仅解释运营规则，未查询商品实时价格，未提交审批或变更数据。"


class ResearchToolTraceItem(BaseModel):
    tool_name: str
    label: str
    summary: str
    duration_ms: int = 0
    status: Literal["succeeded", "failed"] = "succeeded"


class ResearchActionHint(BaseModel):
    action_type: Literal["promotion", "price_change", "restock_view"]
    sku_code: str
    product_name: str | None = None
    label: str
    prompt: str | None = None
    target_route: str | None = None


class ResearchContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop_id: int = Field(gt=0, le=2_147_483_647)
    business_day: date
    slowest_skus: list[str] = Field(default_factory=list)
    top_selling_skus: list[str] = Field(default_factory=list)
    low_stock_skus: list[str] = Field(default_factory=list)
    issue_skus: list[str] = Field(default_factory=list)
    referenced_skus: list[str] = Field(default_factory=list)


class AnalyticsResearchReport(BaseModel):
    headline: str
    facts: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    methodology: str
    data_window: str | None = None
    orchestration_mode: Literal["single", "supervisor"] = "single"
    delegated_agents: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    tool_traces: list[ResearchToolTraceItem] = Field(default_factory=list)
    action_hints: list[ResearchActionHint] = Field(default_factory=list)
    isolation_notice: str = (
        "本分析仅基于本店只读数据库查询结果，严格区分数据事实与运营建议，"
        "未修改任何价格、库存、订单或提交审批。"
    )


class AgentQuery(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    message: str = Field(min_length=1, max_length=500)
    session_id: int | None = Field(default=None, gt=0, le=2_147_483_647)


class QueryIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "sales",
        "analytics_research",
        "promotion",
        "price_change",
        "order_query",
        "refund",
        "knowledge_qa",
        "confirm_plan",
        "unsupported",
    ]
    sku_code: str | None = Field(default=None, max_length=64)
    discount: Decimal | None = None
    duration_days: int | None = None
    start_date: str | None = Field(default=None, max_length=32)
    ambiguous_terms: bool = False
    order_no: str | None = Field(default=None, max_length=64)
    refund_amount: Decimal | None = None
    refund_reason: str | None = Field(default=None, max_length=500)
    exception_only: bool = False
    target_price: Decimal | None = None
    price_change_reason: str | None = None


class ApprovalResolutionSummary(BaseModel):
    approval_id: int
    approval_no: str
    resource_type: str
    resource_no: str
    decision: Literal["approved", "rejected"]
    approver_name: str
    decision_comment: str | None = None
    execution_status: str | None = None
    execution_message: str
    job_no: str | None = None
    thread_id: str
    resumed_at: datetime


class ConversationMemorySummary(BaseModel):
    summary_text: str
    summarized_message_count: int = 0
    window_size: int = 6
    key_entities: list[str] = Field(default_factory=list)
    estimated_tokens_saved: int = 0
    updated_at: datetime


class AgentAnswer(BaseModel):
    kind: Literal[
        "sales",
        "analytics_report",
        "clarify",
        "unsupported",
        "not_found",
        "promotion_clarify",
        "promotion_preview",
        "promotion_blocked",
        "promotion_submitted",
        "price_change_clarify",
        "price_change_preview",
        "price_change_blocked",
        "price_change_submitted",
        "order_info",
        "refund_clarify",
        "refund_preview",
        "refund_blocked",
        "refund_submitted",
        "knowledge_qa",
        "approval_resumed",
    ]
    message: str
    session_id: int | None = None
    task_id: int | None = None
    tool_calls: int = Field(default=0, ge=0)
    sales: SkuSales | None = None
    analytics_report: AnalyticsResearchReport | None = None
    promotion: PromotionPreview | None = None
    promotion_context: PromotionContext | None = None
    pending_plan: PendingPromotionPlan | None = None
    submission: PromotionSubmitResponse | None = None
    price_change: PriceChangePreview | None = None
    price_change_context: PriceChangeContext | None = None
    pending_price_change_plan: PendingPriceChangePlan | None = None
    price_change_submission: PriceChangeSubmitResponse | None = None
    order_result: OrderQueryResult | None = None
    refund: RefundPreview | None = None
    refund_context: RefundContext | None = None
    pending_refund_plan: PendingRefundPlan | None = None
    refund_submission: RefundSubmitResponse | None = None
    knowledge: KnowledgeQaResult | None = None
    research_context: ResearchContext | None = None
    approval_resolution: ApprovalResolutionSummary | None = None
    workflow_thread_id: str | None = None
    workflow_status: Literal["interrupted", "resumed_approved", "resumed_rejected", "cancelled"] | None = None
    memory_summary: ConversationMemorySummary | None = None


class AgentSessionSummary(BaseModel):
    id: int
    shop_id: int
    title: str
    message_count: int = 0
    last_kind: str | None = None
    has_pending_plan: bool = False
    awaiting_follow_up: Literal["promotion", "refund", "price_change"] | None = None
    interrupted_workflows: int = 0
    memory_summary: ConversationMemorySummary | None = None
    created_at: datetime
    updated_at: datetime


class AgentSessionMessageItem(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    answer: AgentAnswer | None = None


class AgentSessionDetail(BaseModel):
    id: int
    shop_id: int
    title: str
    has_pending_plan: bool = False
    awaiting_follow_up: Literal["promotion", "refund", "price_change"] | None = None
    interrupted_workflows: int = 0
    memory_summary: ConversationMemorySummary | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[AgentSessionMessageItem] = Field(default_factory=list)


class CheckpointStepItem(BaseModel):
    checkpoint_id: str
    parent_checkpoint_id: str | None = None
    step: int | None = None
    source: str | None = None
    next_nodes: list[str] = Field(default_factory=list)
    writes_keys: list[str] = Field(default_factory=list)
    interrupted: bool = False
    state_preview: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ApprovalWorkflowTrace(BaseModel):
    approval_id: int
    approval_no: str
    resource_type: str
    thread_id: str
    status: Literal["interrupted", "resumed_approved", "resumed_rejected", "cancelled"]
    interrupt_payload: dict[str, Any] | None = None
    resume_payload: dict[str, Any] | None = None
    resumed_message_id: int | None = None
    created_at: datetime
    resumed_at: datetime | None = None
    history: list[CheckpointStepItem] = Field(default_factory=list)


class AgentSessionCheckpointsResponse(BaseModel):
    session_id: int
    shop_id: int
    main_thread_id: str
    main_history: list[CheckpointStepItem] = Field(default_factory=list)
    approval_workflows: list[ApprovalWorkflowTrace] = Field(default_factory=list)


class AgentSessionRenameRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = Field(min_length=1, max_length=100)


class AgentSessionDeleteResponse(BaseModel):
    deleted: bool = True
    session_id: int
