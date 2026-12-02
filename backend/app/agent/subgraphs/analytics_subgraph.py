import inspect
from datetime import date
from typing import Any, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.research import DeltaCallback, StepCallback, run_readonly_research
from app.agent.tools import ToolCallRecord
from app.core.config import AppSettings
from app.schemas.agent import (
    AnalyticsResearchReport,
    ResearchActionHint,
    ResearchContext,
    ResearchToolTraceItem,
)


class AnalyticsSubgraphState(TypedDict, total=False):
    message: str
    report: AnalyticsResearchReport | None
    facts: list[str]
    suggestions: list[str]
    tool_records: list[ToolCallRecord]
    tool_traces: list[ResearchToolTraceItem]
    action_hints: list[ResearchActionHint]
    research_context: ResearchContext | None


class AnalyticsSubgraphContext(TypedDict):
    shop_id: int
    shop_name: str
    business_day: date
    timezone_name: str
    session_factory: async_sessionmaker[AsyncSession]
    settings: AppSettings | None
    use_llm_planner: NotRequired[bool]
    on_step: NotRequired[StepCallback | None]
    on_delta: NotRequired[DeltaCallback | None]


async def _emit(cb: StepCallback | None, payload: dict[str, Any]) -> None:
    if cb is None:
        return
    outcome = cb(payload)
    if inspect.isawaitable(outcome):
        await outcome


async def run_analytics_node(
    state: AnalyticsSubgraphState,
    runtime: Runtime[AnalyticsSubgraphContext],
) -> AnalyticsSubgraphState:
    ctx = runtime.context
    on_step = ctx.get("on_step")
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "analytics_subgraph",
            "title": "委派经营分析子图（周转 / 热销 / 巡检）",
            "status": "running",
        },
    )
    answer, records = await run_readonly_research(
        state["message"],
        shop_id=ctx["shop_id"],
        shop_name=ctx["shop_name"],
        business_day=ctx["business_day"],
        timezone_name=ctx["timezone_name"],
        session_factory=ctx["session_factory"],
        settings=ctx.get("settings"),
        use_llm_planner=bool(ctx.get("use_llm_planner", False)),
        on_step=on_step,
        on_delta=None,
    )
    report = answer.analytics_report
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "analytics_subgraph",
            "title": "委派经营分析子图（周转 / 热销 / 巡检）",
            "detail": f"完成 {len(records)} 次只读查询",
            "status": "done",
        },
    )
    return {
        "report": report,
        "facts": list(report.facts) if report else [],
        "suggestions": list(report.suggestions) if report else [],
        "tool_records": list(records),
        "tool_traces": list(report.tool_traces) if report else [],
        "action_hints": list(report.action_hints) if report else [],
        "research_context": answer.research_context,
    }


_builder = StateGraph(AnalyticsSubgraphState, context_schema=AnalyticsSubgraphContext)
_builder.add_node("run_analytics", run_analytics_node)
_builder.add_edge(START, "run_analytics")
_builder.add_edge("run_analytics", END)
analytics_subgraph = _builder.compile()
