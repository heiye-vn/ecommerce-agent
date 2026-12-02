import inspect
from typing import Any, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.mcp_bridge import query_order_via_transport
from app.agent.research import StepCallback
from app.agent.tools import ToolCallRecord
from app.core.config import AppSettings
from app.schemas.agent import (
    ORDER_NO_PATTERN,
    OrderQueryResult,
    ResearchToolTraceItem,
)


class AftersalesSubgraphState(TypedDict, total=False):
    message: str
    order_result: OrderQueryResult | None
    facts: list[str]
    suggestions: list[str]
    tool_records: list[ToolCallRecord]
    tool_traces: list[ResearchToolTraceItem]


class AftersalesSubgraphContext(TypedDict):
    shop_id: int
    session_factory: async_sessionmaker[AsyncSession]
    settings: AppSettings | None
    on_step: NotRequired[StepCallback | None]


async def _emit(cb: StepCallback | None, payload: dict[str, Any]) -> None:
    if cb is None:
        return
    outcome = cb(payload)
    if inspect.isawaitable(outcome):
        await outcome


async def diagnose_orders_node(
    state: AftersalesSubgraphState,
    runtime: Runtime[AftersalesSubgraphContext],
) -> AftersalesSubgraphState:
    ctx = runtime.context
    on_step = ctx.get("on_step")
    message = state["message"]
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "aftersales_subgraph",
            "title": "委派售后风控子图（订单与异常诊断）",
            "status": "running",
        },
    )

    order_nos = [m.group().upper() for m in ORDER_NO_PATTERN.finditer(message)]
    target_order_no = order_nos[0] if len(set(order_nos)) == 1 else None
    exception_only = target_order_no is None

    answer, record = await query_order_via_transport(
        ctx["session_factory"],
        shop_id=ctx["shop_id"],
        order_no=target_order_no,
        exception_only=exception_only,
        settings=ctx.get("settings"),
    )
    order_result = answer.order_result
    facts: list[str] = []
    suggestions: list[str] = []

    if order_result and order_result.items:
        facts.append(f"售后订单排查命中 {len(order_result.items)} 笔待关注/异常订单：")
        for item in order_result.items[:5]:
            status_desc = "满足退款资格" if item.can_refund else f"暂不可直接退款（{item.refund_block_reason}）"
            note = f"；异常：{item.exception_note}" if item.exception_note else ""
            facts.append(
                f"订单 {item.order_no}（SKU：{'、'.join(item.sku_codes) or '未知'}）："
                f"实付 ¥{item.paid_amount:.2f}，可退余额 ¥{item.refundable_amount:.2f}，{status_desc}{note}。"
            )
        refundable_items = [item for item in order_result.items if item.can_refund]
        if refundable_items:
            first = refundable_items[0]
            suggestions.append(
                f"对满足退款条件的订单（如 {first.order_no}，最高可退 ¥{first.refundable_amount:.2f}），"
                "可在核对售后规则与凭证后通过对话发起退款预览并提交人工审批。"
            )
    else:
        facts.append("当前店铺未查询到匹配的待处理异常订单。")

    trace = ResearchToolTraceItem(
        tool_name="query_order",
        label="订单售后只读诊断",
        summary=f"命中 {len(order_result.items) if order_result else 0} 笔订单",
        duration_ms=record.duration_ms,
        status="failed" if record.status == "failed" else "succeeded",
    )
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "aftersales_subgraph",
            "title": "委派售后风控子图（订单与异常诊断）",
            "detail": trace.summary,
            "status": "done",
        },
    )
    return {
        "order_result": order_result,
        "facts": facts,
        "suggestions": suggestions,
        "tool_records": [record],
        "tool_traces": [trace],
    }


_builder = StateGraph(AftersalesSubgraphState, context_schema=AftersalesSubgraphContext)
_builder.add_node("diagnose_orders", diagnose_orders_node)
_builder.add_edge(START, "diagnose_orders")
_builder.add_edge("diagnose_orders", END)
aftersales_subgraph = _builder.compile()
