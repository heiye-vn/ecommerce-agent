import inspect
import re
from datetime import date
from typing import Any, NotRequired, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_gateway import classify as _gateway_classify
from app.agent.llm_gateway import classify_with_metadata
from app.agent.llm_gateway import synthesize_knowledge_answer as _gateway_synthesize_knowledge_answer
from app.agent.mcp_bridge import (
    query_order_via_transport,
    query_sales_via_transport,
    search_knowledge_via_transport,
)
from app.agent.research import DeltaCallback, StepCallback, run_readonly_research
from app.agent.supervisor import detect_supervisor_domains, run_supervisor_orchestration
from app.agent.tools import (
    ToolCallRecord,
    preview_price_change_tool,
    preview_promotion_tool,
    preview_refund_tool,
    submit_price_change_approval_tool,
    submit_promotion_approval_tool,
    submit_refund_approval_tool,
)
from app.core.config import AppSettings
from app.models.org import Role
from app.schemas.agent import (
    ORDER_NO_PATTERN,
    SKU_PATTERN,
    AgentAnswer,
    PendingPriceChangePlan,
    PendingPromotionPlan,
    PendingRefundPlan,
    PriceChangeContext,
    PromotionContext,
    QueryIntent,
    RefundContext,
    ResearchContext,
)
from app.services.price_change_preview import parse_price_change_reason, parse_target_price
from app.services.promotion_preview import (
    is_cancel_message,
    is_confirm_message,
    parse_terms,
    resolve_start_date_match,
)
from app.services.refund_preview import parse_refund_amount, parse_refund_reason

# 保留模块级引用，兼容测试通过 monkeypatch.setattr(graph, "classify", ...) 注入意图桩
classify = _gateway_classify
synthesize_knowledge_answer = _gateway_synthesize_knowledge_answer


class QueryState(TypedDict, total=False):
    message: str
    prior_context: PromotionContext | None
    pending_plan: PendingPromotionPlan | None
    prior_refund_context: RefundContext | None
    pending_refund_plan: PendingRefundPlan | None
    prior_price_change_context: PriceChangeContext | None
    pending_price_change_plan: PendingPriceChangePlan | None
    research_context: ResearchContext | None
    intent: QueryIntent
    llm_provider: str | None
    model_name: str | None
    task_type: str
    tool_records: list[ToolCallRecord]
    answer: AgentAnswer


class QueryContext(TypedDict):
    organization_id: int
    shop_id: int
    shop_name: str
    timezone_name: str
    actor_id: int
    actor_roles: NotRequired[list[Role]]
    session_id: int | None
    business_day: date
    session_factory: async_sessionmaker[AsyncSession]
    settings: AppSettings | None
    on_step: NotRequired[StepCallback | None]
    on_delta: NotRequired[DeltaCallback | None]


async def _emit_step(ctx: QueryContext, payload: dict[str, Any]) -> None:
    callback = ctx.get("on_step")
    if callback is None:
        return
    outcome = callback(payload)
    if inspect.isawaitable(outcome):
        await outcome


QUESTION_OR_RULE_SIGNAL = re.compile(
    r"(?:[?？]|什么|怎么|为什么|能不能|能否|可以吗|行不行|是否|多少|哪些|"
    r"规则|制度|政策|规范|手册|异常订单|销量|复盘|周转|日报|看板|查询订单|查看订单|"
    r"清仓|滞销|活动效果|卖得最好|排行|经营|概览)"
)
NON_REFUND_DOMAIN_SIGNAL = re.compile(r"(?:促销|打折|调价|改价)")
NON_PRICE_CHANGE_DOMAIN_SIGNAL = re.compile(r"(?:促销|打折|退款)")
BATCH_REFERENCE_SIGNAL = re.compile(
    r"(?:那几个|这几个|这些|那批|所有|全部|一起|都给|都做|都打|都调|批量|前\s*[2-9一二两三四五]|前几)"
)
SLOW_REFERENCE_SIGNAL = re.compile(r"(?:周转最慢|周转慢|滞销|清仓|动销慢)")
TOP_REFERENCE_SIGNAL = re.compile(r"(?:卖得最好|热销|销量最高|畅销|第一名|排第一|top\s*1)", re.IGNORECASE)
LOW_STOCK_REFERENCE_SIGNAL = re.compile(r"(?:低库存|补货|缺货|库存预警)")
ISSUE_REFERENCE_SIGNAL = re.compile(r"(?:毛利|倒挂|资料异常|问题商品|巡检)")
GENERIC_SINGLE_REFERENCE_SIGNAL = re.compile(
    r"(?:刚才那个|上面那个|这个商品|那个商品|这个\s*sku|那个\s*sku|它)",
    re.IGNORECASE,
)


def _preserve_research_context(
    answer: AgentAnswer,
    research_ctx: ResearchContext | None,
    shop_id: int,
) -> AgentAnswer:
    if answer.research_context is not None:
        return answer
    if research_ctx is None or research_ctx.shop_id != shop_id:
        return answer
    return answer.model_copy(update={"research_context": research_ctx})


def _resolve_referenced_sku(
    message: str,
    research_ctx: ResearchContext | None,
    shop_id: int,
) -> tuple[str | None, str | None, str | None]:
    """根据同店只读分析上下文受控解析单个指代 SKU；批量或模糊指代返回拦截原因。"""
    if BATCH_REFERENCE_SIGNAL.search(message):
        return None, None, "batch"
    if research_ctx is None or research_ctx.shop_id != shop_id:
        return None, None, None

    if SLOW_REFERENCE_SIGNAL.search(message):
        if research_ctx.slowest_skus:
            return research_ctx.slowest_skus[0], "上轮库存周转分析", None
        return None, None, "ambiguous" if research_ctx.referenced_skus else None

    if TOP_REFERENCE_SIGNAL.search(message):
        if research_ctx.top_selling_skus:
            return research_ctx.top_selling_skus[0], "上轮热销排行", None
        return None, None, "ambiguous" if research_ctx.referenced_skus else None

    if LOW_STOCK_REFERENCE_SIGNAL.search(message):
        if research_ctx.low_stock_skus:
            return research_ctx.low_stock_skus[0], "上轮库存与补货分析", None
        return None, None, "ambiguous" if research_ctx.referenced_skus else None

    if ISSUE_REFERENCE_SIGNAL.search(message):
        if research_ctx.issue_skus:
            return research_ctx.issue_skus[0], "上轮商品资料巡检", None
        return None, None, "ambiguous" if research_ctx.referenced_skus else None

    if GENERIC_SINGLE_REFERENCE_SIGNAL.search(message):
        if len(research_ctx.referenced_skus) == 1:
            return research_ctx.referenced_skus[0], "上轮只读分析结果", None
        if len(research_ctx.referenced_skus) > 1:
            return None, None, "ambiguous"

    return None, None, None


def _matches_promotion_follow_up(message: str) -> bool:
    if QUESTION_OR_RULE_SIGNAL.search(message):
        return False
    match, ambiguous = resolve_start_date_match(message, is_follow_up=True)
    return match is not None or ambiguous


def _matches_refund_follow_up(message: str, prior: RefundContext) -> bool:
    if QUESTION_OR_RULE_SIGNAL.search(message) or NON_REFUND_DOMAIN_SIGNAL.search(message):
        return False
    if prior.amount is None:
        has_amount = parse_refund_amount(message, amount_hint=None, allow_bare_number=True) is not None
        has_reason = parse_refund_reason(message, reason_hint=None, allow_free_text=False) is not None
        return has_amount or has_reason
    if prior.reason is None:
        return parse_refund_reason(message, reason_hint=None, allow_free_text=True) is not None
    return False


def _matches_price_change_follow_up(message: str, prior: PriceChangeContext) -> bool:
    if QUESTION_OR_RULE_SIGNAL.search(message) or NON_PRICE_CHANGE_DOMAIN_SIGNAL.search(message):
        return False
    if prior.target_price is None:
        has_price = parse_target_price(message, price_hint=None, allow_bare_number=True) is not None
        has_reason = parse_price_change_reason(message, reason_hint=None, allow_free_text=False) is not None
        return has_price or has_reason
    if prior.reason is None:
        return parse_price_change_reason(message, reason_hint=None, allow_free_text=True) is not None
    return False


def route_entry(state: QueryState) -> str:
    pending_price_change = state.get("pending_price_change_plan")
    pending_refund = state.get("pending_refund_plan")
    pending_promo = state.get("pending_plan")
    prior_price_change = state.get("prior_price_change_context")
    prior_refund = state.get("prior_refund_context")
    prior_promo = state.get("prior_context")
    has_active_flow = any(
        item is not None
        for item in (
            pending_price_change,
            pending_refund,
            pending_promo,
            prior_price_change,
            prior_refund,
            prior_promo,
        )
    )
    message = state["message"]
    if has_active_flow and is_cancel_message(message):
        return "cancel_active_flow"
    if (
        pending_price_change is not None
        or pending_refund is not None
        or pending_promo is not None
    ) and is_confirm_message(message):
        return "confirm_active_plan"

    has_new_entity = bool(SKU_PATTERN.search(message) or ORDER_NO_PATTERN.search(message))
    if not has_new_entity:
        if prior_price_change is not None and _matches_price_change_follow_up(message, prior_price_change):
            return "follow_up_price_change"
        if prior_refund is not None and _matches_refund_follow_up(message, prior_refund):
            return "follow_up_refund"
        if prior_promo is not None and _matches_promotion_follow_up(message):
            return "follow_up_promotion"
    return "recognize"


async def _submit_pending_plan(
    plan: PendingPromotionPlan,
    ctx: QueryContext,
) -> dict[str, object]:
    if plan.shop_id != ctx["shop_id"]:
        return {
            "task_type": "promotion_submit",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="unsupported",
                message="该方案属于另一家店铺，请切回原店铺后再确认提交。",
                tool_calls=0,
            ),
        }
    session_prefix = f"agent-session-{ctx['session_id']}" if ctx["session_id"] is not None else "agent-plan"
    idempotency_key = f"{session_prefix}-plan-{plan.plan_key}"
    submission, error_msg, record = await submit_promotion_approval_tool(
        ctx["session_factory"],
        organization_id=ctx["organization_id"],
        shop_id=ctx["shop_id"],
        shop_name=ctx["shop_name"],
        timezone_name=ctx["timezone_name"],
        actor_id=ctx["actor_id"],
        business_day=ctx["business_day"],
        plan=plan,
        idempotency_key=idempotency_key,
    )
    if submission is None:
        return {
            "task_type": "promotion_submit",
            "tool_records": [record],
            "answer": AgentAnswer(
                kind="promotion_blocked",
                message=error_msg or "促销方案校验未通过，无法提交审批。",
                tool_calls=1,
                pending_plan=plan,
            ),
        }
    if submission.replayed:
        msg = (
            f"同一版本方案已提交审批，直接返回原审批单 {submission.approval_no}"
            f"（活动 {submission.promotion_no} · V{submission.version}），未重复建单。"
        )
    else:
        msg = (
            f"已提交人工审批，审批单号 {submission.approval_no}"
            f"（活动 {submission.promotion_no} · V{submission.version}），等待本店其他审批员处理。"
        )
    return {
        "task_type": "promotion_submit",
        "tool_records": [record],
        "answer": AgentAnswer(
            kind="promotion_submitted",
            message=msg,
            tool_calls=1,
            submission=submission,
            pending_plan=plan,
        ),
    }


async def _submit_pending_refund_plan(
    plan: PendingRefundPlan,
    ctx: QueryContext,
) -> dict[str, object]:
    if plan.shop_id != ctx["shop_id"]:
        return {
            "task_type": "refund_submit",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="unsupported",
                message="该退款方案属于另一家店铺，请切回原店铺后再确认提交。",
                tool_calls=0,
            ),
        }
    session_prefix = f"agent-session-{ctx['session_id']}" if ctx["session_id"] is not None else "agent-refund"
    idempotency_key = f"{session_prefix}-refund-{plan.plan_key}"
    submission, error_msg, record = await submit_refund_approval_tool(
        ctx["session_factory"],
        organization_id=ctx["organization_id"],
        shop_id=ctx["shop_id"],
        shop_name=ctx["shop_name"],
        actor_id=ctx["actor_id"],
        business_day=ctx["business_day"],
        plan=plan,
        idempotency_key=idempotency_key,
    )
    if submission is None:
        return {
            "task_type": "refund_submit",
            "tool_records": [record],
            "answer": AgentAnswer(
                kind="refund_blocked",
                message=error_msg or "退款方案校验未通过，无法提交审批。",
                tool_calls=1,
                pending_refund_plan=plan,
            ),
        }
    if submission.replayed:
        msg = (
            f"同一退款方案已提交审批，直接返回原审批单 {submission.approval_no}"
            f"（退款单 {submission.refund_no}），未重复建单。"
        )
    else:
        msg = (
            f"已提交退款人工审批，审批单号 {submission.approval_no}"
            f"（退款单 {submission.refund_no} · ¥{submission.amount:.2f}），等待本店其他审批员处理。"
        )
    return {
        "task_type": "refund_submit",
        "tool_records": [record],
        "answer": AgentAnswer(
            kind="refund_submitted",
            message=msg,
            tool_calls=1,
            refund_submission=submission,
            pending_refund_plan=plan,
        ),
    }


async def _submit_pending_price_change_plan(
    plan: PendingPriceChangePlan,
    ctx: QueryContext,
) -> dict[str, object]:
    if plan.shop_id != ctx["shop_id"]:
        return {
            "task_type": "price_change_submit",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="unsupported",
                message="该调价方案属于另一家店铺，请切回原店铺后再确认提交。",
                tool_calls=0,
            ),
        }
    session_prefix = f"agent-session-{ctx['session_id']}" if ctx["session_id"] is not None else "agent-price"
    idempotency_key = f"{session_prefix}-price-{plan.plan_key}"
    submission, error_msg, record = await submit_price_change_approval_tool(
        ctx["session_factory"],
        organization_id=ctx["organization_id"],
        shop_id=ctx["shop_id"],
        shop_name=ctx["shop_name"],
        actor_id=ctx["actor_id"],
        business_day=ctx["business_day"],
        plan=plan,
        idempotency_key=idempotency_key,
    )
    if submission is None:
        return {
            "task_type": "price_change_submit",
            "tool_records": [record],
            "answer": AgentAnswer(
                kind="price_change_blocked",
                message=error_msg or "调价方案校验未通过，无法提交审批。",
                tool_calls=1,
                pending_price_change_plan=plan,
            ),
        }
    if submission.replayed:
        msg = (
            f"同一调价方案已提交审批，直接返回原审批单 {submission.approval_no}"
            f"（调价单 {submission.request_no}），未重复建单。"
        )
    else:
        msg = (
            f"已提交调价人工审批，审批单号 {submission.approval_no}"
            f"（调价单 {submission.request_no} · ¥{submission.old_price:.2f} → ¥{submission.new_price:.2f}），"
            "等待本店其他审批员处理。"
        )
    return {
        "task_type": "price_change_submit",
        "tool_records": [record],
        "answer": AgentAnswer(
            kind="price_change_submitted",
            message=msg,
            tool_calls=1,
            price_change_submission=submission,
            pending_price_change_plan=plan,
        ),
    }


async def cancel_active_flow(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    """显式取消当前待补充或待确认的操作流程并清空会话槽位上下文。"""
    return {
        "task_type": "flow_cancelled",
        "tool_records": [],
        "answer": AgentAnswer(
            kind="clarify",
            message="已取消当前待补充或待确认的操作流程，您可以直接开始新的查询或业务指令。",
        ),
    }


async def confirm_active_plan(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    pending_price_change = state.get("pending_price_change_plan")
    if pending_price_change is not None:
        return await _submit_pending_price_change_plan(pending_price_change, runtime.context)
    pending_refund = state.get("pending_refund_plan")
    if pending_refund is not None:
        return await _submit_pending_refund_plan(pending_refund, runtime.context)
    plan = state["pending_plan"]
    assert plan is not None
    return await _submit_pending_plan(plan, runtime.context)


async def follow_up_promotion(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    prior = state["prior_context"]
    assert prior is not None
    ctx = runtime.context
    match, ambiguous = resolve_start_date_match(state["message"], is_follow_up=True)
    if ambiguous:
        return {
            "task_type": "promotion_preview",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="promotion_clarify",
                message="请指定一个活动开始日期，例如 11 月 22 日开始。活动从店铺当地日期的 00:00 开始。",
                promotion_context=prior,
            ),
        }
    answer, record = await preview_promotion_tool(
        ctx["session_factory"],
        terms=prior,
        business_day=ctx["business_day"],
        start_match=match,
        timezone_name=ctx["timezone_name"],
    )
    answer.tool_calls = 1
    answer = _preserve_research_context(answer, state.get("research_context"), ctx["shop_id"])
    return {
        "task_type": "promotion_preview",
        "tool_records": [record],
        "answer": answer,
    }


async def follow_up_refund(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    prior = state["prior_refund_context"]
    assert prior is not None
    ctx = runtime.context
    amount = parse_refund_amount(
        state["message"],
        amount_hint=prior.amount,
        allow_bare_number=(prior.amount is None),
    )
    reason = parse_refund_reason(
        state["message"],
        reason_hint=prior.reason,
        allow_free_text=(prior.reason is None and amount is not None),
    )
    answer, record = await preview_refund_tool(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        order_no=prior.order_no,
        amount=amount,
        reason=reason,
    )
    answer.tool_calls = 1
    return {
        "task_type": "refund_preview",
        "tool_records": [record],
        "answer": answer,
    }


async def follow_up_price_change(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    prior = state["prior_price_change_context"]
    assert prior is not None
    ctx = runtime.context
    target_price = parse_target_price(
        state["message"],
        price_hint=prior.target_price,
        allow_bare_number=(prior.target_price is None),
    )
    reason = parse_price_change_reason(
        state["message"],
        reason_hint=prior.reason,
        allow_free_text=(prior.reason is None and target_price is not None),
    )
    answer, record = await preview_price_change_tool(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        sku_code=prior.sku_code,
        target_price=target_price,
        reason=reason,
    )
    answer.tool_calls = 1
    answer = _preserve_research_context(answer, state.get("research_context"), ctx["shop_id"])
    return {
        "task_type": "price_change_preview",
        "tool_records": [record],
        "answer": answer,
    }


async def recognize(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    await _emit_step(
        runtime.context,
        {"step": "recognize", "title": "识别运营意图与约束", "status": "running"},
    )
    if classify is not _gateway_classify:
        intent = await classify(state["message"])
        await _emit_step(
            runtime.context,
            {
                "step": "recognize",
                "title": "识别运营意图与约束",
                "detail": intent.kind,
                "status": "done",
            },
        )
        return {"intent": intent, "llm_provider": "stub", "model_name": "stub"}
    result = await classify_with_metadata(state["message"], settings=runtime.context["settings"])
    await _emit_step(
        runtime.context,
        {
            "step": "recognize",
            "title": "识别运营意图与约束",
            "detail": result.intent.kind,
            "status": "done",
        },
    )
    return {
        "intent": result.intent,
        "llm_provider": result.llm_provider,
        "model_name": result.model_name,
    }


async def _handle_confirm_plan(state: QueryState, ctx: QueryContext) -> dict[str, object]:
    pending_price_change = state.get("pending_price_change_plan")
    if pending_price_change is not None:
        return await _submit_pending_price_change_plan(pending_price_change, ctx)
    pending_refund = state.get("pending_refund_plan")
    if pending_refund is not None:
        return await _submit_pending_refund_plan(pending_refund, ctx)
    pending_plan = state.get("pending_plan")
    if pending_plan is not None:
        return await _submit_pending_plan(pending_plan, ctx)
    return {
        "task_type": "plan_submit",
        "tool_records": [],
        "answer": AgentAnswer(
            kind="clarify",
            message="当前会话还没有待确认的完整方案，请先生成促销、调价或退款预览并补齐必要参数。",
        ),
    }


async def _handle_order_query(
    message: str,
    intent: QueryIntent,
    ctx: QueryContext,
) -> dict[str, object]:
    order_nos = {m.group().upper() for m in ORDER_NO_PATTERN.finditer(message)}
    if len(order_nos) > 1:
        return {
            "task_type": "order_query",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="clarify",
                message="一次仅支持查询单笔订单，请指定一个明确的订单编号，例如：查看订单 ORD-20261111-01。",
            ),
        }
    target_order_no: str | None = None
    if len(order_nos) == 1:
        mentioned = next(iter(order_nos))
        if intent.order_no and intent.order_no.upper() != mentioned:
            return {
                "task_type": "order_query",
                "tool_records": [],
                "answer": AgentAnswer(
                    kind="clarify",
                    message="请确认需要查询的单个订单编号，例如：查看订单 ORD-20261111-01。",
                ),
            }
        target_order_no = mentioned
    exception_only = intent.exception_only or ("异常" in message or "复核" in message)
    answer, record = await query_order_via_transport(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        order_no=target_order_no,
        exception_only=exception_only,
        settings=ctx.get("settings"),
    )
    answer.tool_calls = 1
    return {
        "task_type": "order_query",
        "tool_records": [record],
        "answer": answer,
    }


async def _handle_refund(
    message: str,
    intent: QueryIntent,
    ctx: QueryContext,
) -> dict[str, object]:
    order_nos = {m.group().upper() for m in ORDER_NO_PATTERN.finditer(message)}
    code = intent.order_no
    if not code or len(order_nos) != 1 or code.upper() not in order_nos:
        return {
            "task_type": "refund_preview",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="clarify",
                message="请提供一条明确的订单编号发起退款，例如：给 ORD-20261111-01 退 50 元，原因部分商品售后。",
            ),
        }
    order_no = code.upper()
    amount = parse_refund_amount(message, amount_hint=intent.refund_amount)
    reason = parse_refund_reason(message, reason_hint=intent.refund_reason)
    answer, record = await preview_refund_tool(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        order_no=order_no,
        amount=amount,
        reason=reason,
    )
    answer.tool_calls = 1
    return {
        "task_type": "refund_preview",
        "tool_records": [record],
        "answer": answer,
    }


async def respond(state: QueryState, runtime: Runtime[QueryContext]) -> dict[str, object]:
    intent = state["intent"]
    ctx = runtime.context
    if intent.kind == "confirm_plan":
        return await _handle_confirm_plan(state, ctx)

    if intent.kind in {"analytics_research", "order_query", "knowledge_qa"}:
        supervisor_domains = detect_supervisor_domains(state["message"])
        if len(supervisor_domains) >= 2:
            answer, records = await run_supervisor_orchestration(
                state["message"],
                organization_id=ctx["organization_id"],
                shop_id=ctx["shop_id"],
                shop_name=ctx["shop_name"],
                business_day=ctx["business_day"],
                timezone_name=ctx["timezone_name"],
                actor_roles=ctx.get("actor_roles", [Role.OPERATOR]),
                session_factory=ctx["session_factory"],
                settings=ctx.get("settings"),
                use_llm_synthesizer=(classify is _gateway_classify),
                on_step=ctx.get("on_step"),
                on_delta=ctx.get("on_delta"),
            )
            return {
                "task_type": "supervisor_research",
                "tool_records": records,
                "answer": answer,
            }

    if intent.kind == "knowledge_qa":
        await _emit_step(
            ctx,
            {"step": "tool_call", "tool_name": "search_knowledge", "title": "检索运营规则知识库", "status": "running"},
        )
        qa_result, record = await search_knowledge_via_transport(
            ctx["session_factory"],
            organization_id=ctx["organization_id"],
            shop_id=ctx["shop_id"],
            actor_roles=ctx.get("actor_roles", [Role.OPERATOR]),
            query=state["message"],
            settings=ctx.get("settings"),
        )
        await _emit_step(
            ctx,
            {
                "step": "tool_call",
                "tool_name": "search_knowledge",
                "title": "检索运营规则知识库",
                "detail": f"命中 {len(qa_result.citations)} 条引用",
                "status": "done",
            },
        )
        if synthesize_knowledge_answer is _gateway_synthesize_knowledge_answer:
            answer_text = await synthesize_knowledge_answer(
                state["message"],
                qa_result.citations,
                settings=ctx.get("settings"),
                on_delta=ctx.get("on_delta"),
            )
        else:
            answer_text = await synthesize_knowledge_answer(
                state["message"],
                qa_result.citations,
                settings=ctx.get("settings"),
            )
        return {
            "task_type": "knowledge_qa",
            "tool_records": [record],
            "answer": AgentAnswer(
                kind="knowledge_qa",
                message=answer_text,
                tool_calls=1,
                knowledge=qa_result,
            ),
        }

    if intent.kind == "analytics_research":
        answer, records = await run_readonly_research(
            state["message"],
            shop_id=ctx["shop_id"],
            shop_name=ctx["shop_name"],
            business_day=ctx["business_day"],
            timezone_name=ctx["timezone_name"],
            session_factory=ctx["session_factory"],
            settings=ctx.get("settings"),
            use_llm_planner=(classify is _gateway_classify),
            on_step=ctx.get("on_step"),
            on_delta=ctx.get("on_delta"),
        )
        return {
            "task_type": "analytics_research",
            "tool_records": records,
            "answer": answer,
        }

    if intent.kind == "order_query":
        return await _handle_order_query(state["message"], intent, ctx)

    if intent.kind == "refund":
        return await _handle_refund(state["message"], intent, ctx)

    if intent.kind == "unsupported":
        return {
            "task_type": "unsupported",
            "tool_records": [],
            "answer": AgentAnswer(
                kind="unsupported",
                message=(
                    "当前支持本店单 SKU 近 7 天销量查询、促销预览与送审、商品调价预览与送审、"
                    "订单/异常订单诊断，以及退款预览与送审（审批裁决需由审批员完成，库存操作请在商品运营页执行）。"
                ),
            ),
        }

    research_ctx = state.get("research_context")
    codes = {match.group().upper() for match in SKU_PATTERN.finditer(state["message"])}
    code = intent.sku_code
    resolution_prefix = ""

    if not codes and not code:
        resolved_sku, resolution_note, reject_reason = _resolve_referenced_sku(
            state["message"], research_ctx, ctx["shop_id"]
        )
        if reject_reason == "batch":
            return {
                "task_type": intent.kind,
                "tool_records": [],
                "answer": _preserve_research_context(
                    AgentAnswer(
                        kind="unsupported",
                        message="暂不支持对多个商品批量执行促销或调价，请指定单个 SKU 编码生成预览方案。",
                    ),
                    research_ctx,
                    ctx["shop_id"],
                ),
            }
        if reject_reason == "ambiguous":
            candidates = "、".join(research_ctx.referenced_skus[:4]) if research_ctx else ""
            hint = f"（上轮涉及：{candidates}）" if candidates else ""
            return {
                "task_type": intent.kind,
                "tool_records": [],
                "answer": _preserve_research_context(
                    AgentAnswer(
                        kind="clarify",
                        message=(
                            f"上轮分析涉及多个商品{hint}，请明确指定单个 SKU 编码，"
                            "例如：给 SKU-001 做 8 折、持续 3 天的促销。"
                        ),
                    ),
                    research_ctx,
                    ctx["shop_id"],
                ),
            }
        if resolved_sku is not None:
            sku_code = resolved_sku
            resolution_prefix = f"已根据{resolution_note}锁定 {resolved_sku}。"
        else:
            return {
                "task_type": intent.kind,
                "tool_records": [],
                "answer": _preserve_research_context(
                    AgentAnswer(
                        kind="clarify",
                        message="请提供一个明确的 SKU 编码，例如：查一下 SKU-001 最近 7 天销量。",
                    ),
                    research_ctx,
                    ctx["shop_id"],
                ),
            }
    elif not code or len(codes) != 1 or code.upper() not in codes or not re.fullmatch(SKU_PATTERN, code):
        return {
            "task_type": intent.kind,
            "tool_records": [],
            "answer": _preserve_research_context(
                AgentAnswer(
                    kind="clarify",
                    message="请提供一个明确的 SKU 编码，例如：查一下 SKU-001 最近 7 天销量。",
                ),
                research_ctx,
                ctx["shop_id"],
            ),
        }
    else:
        sku_code = code.upper()

    if intent.kind == "price_change":
        target_price = parse_target_price(state["message"], price_hint=intent.target_price)
        reason = parse_price_change_reason(state["message"], reason_hint=intent.price_change_reason)
        answer, record = await preview_price_change_tool(
            ctx["session_factory"],
            shop_id=ctx["shop_id"],
            sku_code=sku_code,
            target_price=target_price,
            reason=reason,
        )
        answer.tool_calls = 1
        if resolution_prefix and not answer.message.startswith(resolution_prefix):
            answer.message = f"{resolution_prefix}{answer.message}"
        answer = _preserve_research_context(answer, research_ctx, ctx["shop_id"])
        return {
            "task_type": "price_change_preview",
            "tool_records": [record],
            "answer": answer,
        }

    if intent.kind == "promotion":
        terms = parse_terms(
            ctx["shop_id"],
            sku_code,
            state["message"],
            discount_hint=intent.discount,
            duration_hint=intent.duration_days,
            ambiguous_hint=intent.ambiguous_terms,
        )
        if terms is None:
            return {
                "task_type": "promotion_preview",
                "tool_records": [],
                "answer": _preserve_research_context(
                    AgentAnswer(
                        kind="clarify",
                        message=(
                            f"{resolution_prefix}请提供单一折扣和整数天数。库存使用沙箱固定门槛 100 件，"
                            f"例如：给 {sku_code} 做 8 折、持续 3 天的促销。"
                        ),
                    ),
                    research_ctx,
                    ctx["shop_id"],
                ),
            }
        start_match, ambiguous_date = resolve_start_date_match(
            state["message"],
            is_follow_up=False,
            start_date_hint=intent.start_date,
        )
        if ambiguous_date:
            return {
                "task_type": "promotion_preview",
                "tool_records": [],
                "answer": _preserve_research_context(
                    AgentAnswer(
                        kind="clarify",
                        message=(
                            f"{resolution_prefix}请指定一个活动开始日期，"
                            "例如 11 月 22 日开始。活动从店铺当地日期的 00:00 开始。"
                        ),
                    ),
                    research_ctx,
                    ctx["shop_id"],
                ),
            }
        answer, record = await preview_promotion_tool(
            ctx["session_factory"],
            terms=terms,
            business_day=ctx["business_day"],
            start_match=start_match,
            timezone_name=ctx["timezone_name"],
        )
        answer.tool_calls = 1
        if resolution_prefix and not answer.message.startswith(resolution_prefix):
            answer.message = f"{resolution_prefix}{answer.message}"
        answer = _preserve_research_context(answer, research_ctx, ctx["shop_id"])
        return {
            "task_type": "promotion_preview",
            "tool_records": [record],
            "answer": answer,
        }

    sales, record = await query_sales_via_transport(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        sku_code=sku_code,
        as_of=ctx["business_day"],
        timezone_name=ctx["timezone_name"],
        settings=ctx.get("settings"),
    )
    if sales is None:
        return {
            "task_type": "sales_query",
            "tool_records": [record],
            "answer": _preserve_research_context(
                AgentAnswer(
                    kind="not_found",
                    message=f"{resolution_prefix}当前店铺没有找到 {sku_code}。请核对编码后重试。",
                    tool_calls=1,
                ),
                research_ctx,
                ctx["shop_id"],
            ),
        }
    return {
        "task_type": "sales_query",
        "tool_records": [record],
        "answer": _preserve_research_context(
            AgentAnswer(
                kind="sales",
                message=(
                    f"{resolution_prefix}{sales.sku_code} 在当前店铺最近 7 个完整自然日共售出 {sales.units_sold} 件。"
                ),
                sales=sales,
                tool_calls=1,
            ),
            research_ctx,
            ctx["shop_id"],
        ),
    }


builder = StateGraph(QueryState, context_schema=QueryContext)
builder.add_node("cancel_active_flow", cancel_active_flow)
builder.add_node("confirm_active_plan", confirm_active_plan)
builder.add_node("follow_up_promotion", follow_up_promotion)
builder.add_node("follow_up_refund", follow_up_refund)
builder.add_node("follow_up_price_change", follow_up_price_change)
builder.add_node("recognize", recognize)
builder.add_node("respond", respond)
builder.add_conditional_edges(
    START,
    route_entry,
    {
        "cancel_active_flow": "cancel_active_flow",
        "confirm_active_plan": "confirm_active_plan",
        "follow_up_promotion": "follow_up_promotion",
        "follow_up_refund": "follow_up_refund",
        "follow_up_price_change": "follow_up_price_change",
        "recognize": "recognize",
    },
)
builder.add_edge("cancel_active_flow", END)
builder.add_edge("confirm_active_plan", END)
builder.add_edge("follow_up_promotion", END)
builder.add_edge("follow_up_refund", END)
builder.add_edge("follow_up_price_change", END)
builder.add_edge("recognize", "respond")
builder.add_edge("respond", END)


def compile_query_graph(checkpointer: BaseCheckpointSaver[Any] | None = None) -> Any:
    return builder.compile(checkpointer=checkpointer)


query_graph = compile_query_graph()
