import inspect
import logging
import re
from datetime import date
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_gateway import extract_chunk_text, get_chat_client
from app.agent.research import DeltaCallback, StepCallback
from app.agent.subgraphs import aftersales_subgraph, analytics_subgraph, knowledge_subgraph
from app.agent.tools import ToolCallRecord
from app.core.config import AppSettings
from app.models.org import Role
from app.schemas.agent import (
    AgentAnswer,
    AnalyticsResearchReport,
    KnowledgeQaResult,
    OrderQueryResult,
    ResearchActionHint,
    ResearchContext,
    ResearchToolTraceItem,
)

logger = logging.getLogger(__name__)

SupervisorDomain = Literal["analytics", "aftersales", "knowledge"]

_WRITE_ACTION_GUARD = re.compile(
    r"(?:确认刚才|确认方案|提交审批|打\s*[0-9.]+\s*折|调价到|改价到|售价调到|退\s*[0-9.]+\s*元)"
)
_ANALYTICS_SIGNAL = re.compile(
    r"(?:周转|滞销|清仓|排行|热销|畅销|概览|日报|经营|复盘|活动效果|促销效果|"
    r"补货|资料巡检|毛利|GMV|客单价|销量)"
)
_AFTERSALES_SIGNAL = re.compile(
    r"(?:异常订单|订单诊断|排查订单|退货|退款资格|退款条件|可退|售后订单|ORD-[A-Za-z0-9-]+)"
)
_KNOWLEDGE_SIGNAL = re.compile(
    r"(?:规则|制度|政策|规范|手册|条款|红线|标准)"
)

_AGENT_DISPLAY_NAMES: dict[SupervisorDomain, str] = {
    "analytics": "经营分析专家",
    "aftersales": "售后风控专家",
    "knowledge": "规则知识库专家",
}


def detect_supervisor_domains(message: str) -> list[SupervisorDomain]:
    """检测复合只读请求命中的业务子域；包含显式写操作动作时返回空列表避免抢占写流程。"""
    if _WRITE_ACTION_GUARD.search(message):
        return []
    domains: list[SupervisorDomain] = []
    if _ANALYTICS_SIGNAL.search(message):
        domains.append("analytics")
    if _AFTERSALES_SIGNAL.search(message):
        domains.append("aftersales")
    if _KNOWLEDGE_SIGNAL.search(message):
        domains.append("knowledge")
    return domains


class SupervisorState(TypedDict, total=False):
    message: str
    pending_workers: list[SupervisorDomain]
    completed_workers: list[SupervisorDomain]
    delegated_agents: list[str]
    analytics_report: AnalyticsResearchReport | None
    order_result: OrderQueryResult | None
    knowledge: KnowledgeQaResult | None
    facts: list[str]
    suggestions: list[str]
    tool_records: list[ToolCallRecord]
    tool_traces: list[ResearchToolTraceItem]
    action_hints: list[ResearchActionHint]
    research_context: ResearchContext | None
    answer: AgentAnswer


class SupervisorContext(TypedDict):
    organization_id: int
    shop_id: int
    shop_name: str
    business_day: date
    timezone_name: str
    actor_roles: list[Role]
    session_factory: async_sessionmaker[AsyncSession]
    settings: AppSettings | None
    use_llm_synthesizer: NotRequired[bool]
    on_step: NotRequired[StepCallback | None]
    on_delta: NotRequired[DeltaCallback | None]


async def _emit_step(cb: StepCallback | None, payload: dict[str, Any]) -> None:
    if cb is None:
        return
    outcome = cb(payload)
    if inspect.isawaitable(outcome):
        await outcome


async def _emit_delta(cb: DeltaCallback | None, text: str) -> None:
    if cb is None or not text:
        return
    outcome = cb(text)
    if inspect.isawaitable(outcome):
        await outcome


async def supervisor_plan_node(
    state: SupervisorState,
    runtime: Runtime[SupervisorContext],
) -> SupervisorState:
    domains = detect_supervisor_domains(state["message"])
    if not domains:
        domains = ["analytics"]
    agent_names = [_AGENT_DISPLAY_NAMES[d] for d in domains]
    await _emit_step(
        runtime.context.get("on_step"),
        {
            "step": "delegate",
            "tool_name": "supervisor",
            "title": "Supervisor 拆解并编排跨领域任务",
            "detail": f"委派 {' → '.join(agent_names)}",
            "status": "done",
        },
    )
    return {
        "pending_workers": domains,
        "completed_workers": [],
        "delegated_agents": agent_names,
        "facts": [],
        "suggestions": [],
        "tool_records": [],
        "tool_traces": [],
        "action_hints": [],
    }


def _route_next_worker(state: SupervisorState) -> str:
    pending = state.get("pending_workers") or []
    if not pending:
        return "synthesize_composite"
    nxt = pending[0]
    if nxt == "analytics":
        return "analytics_worker"
    if nxt == "aftersales":
        return "aftersales_worker"
    return "knowledge_worker"


async def analytics_worker_node(
    state: SupervisorState,
    runtime: Runtime[SupervisorContext],
) -> SupervisorState:
    ctx = runtime.context
    res = await analytics_subgraph.ainvoke(
        {"message": state["message"]},
        context={
            "shop_id": ctx["shop_id"],
            "shop_name": ctx["shop_name"],
            "business_day": ctx["business_day"],
            "timezone_name": ctx["timezone_name"],
            "session_factory": ctx["session_factory"],
            "settings": ctx.get("settings"),
            "use_llm_planner": bool(ctx.get("use_llm_synthesizer", False)),
            "on_step": ctx.get("on_step"),
        },
    )
    remaining: list[SupervisorDomain] = [
        w for w in (state.get("pending_workers") or []) if w != "analytics"
    ]
    completed: list[SupervisorDomain] = [*list(state.get("completed_workers") or []), "analytics"]
    return {
        "pending_workers": remaining,
        "completed_workers": completed,
        "analytics_report": res.get("report"),
        "facts": [*list(state.get("facts") or []), *list(res.get("facts") or [])],
        "suggestions": [*list(state.get("suggestions") or []), *list(res.get("suggestions") or [])],
        "tool_records": [*list(state.get("tool_records") or []), *list(res.get("tool_records") or [])],
        "tool_traces": [*list(state.get("tool_traces") or []), *list(res.get("tool_traces") or [])],
        "action_hints": [*list(state.get("action_hints") or []), *list(res.get("action_hints") or [])],
        "research_context": res.get("research_context"),
    }


async def aftersales_worker_node(
    state: SupervisorState,
    runtime: Runtime[SupervisorContext],
) -> SupervisorState:
    ctx = runtime.context
    res = await aftersales_subgraph.ainvoke(
        {"message": state["message"]},
        context={
            "shop_id": ctx["shop_id"],
            "session_factory": ctx["session_factory"],
            "settings": ctx.get("settings"),
            "on_step": ctx.get("on_step"),
        },
    )
    remaining: list[SupervisorDomain] = [
        w for w in (state.get("pending_workers") or []) if w != "aftersales"
    ]
    completed: list[SupervisorDomain] = [*list(state.get("completed_workers") or []), "aftersales"]
    return {
        "pending_workers": remaining,
        "completed_workers": completed,
        "order_result": res.get("order_result"),
        "facts": [*list(state.get("facts") or []), *list(res.get("facts") or [])],
        "suggestions": [*list(state.get("suggestions") or []), *list(res.get("suggestions") or [])],
        "tool_records": [*list(state.get("tool_records") or []), *list(res.get("tool_records") or [])],
        "tool_traces": [*list(state.get("tool_traces") or []), *list(res.get("tool_traces") or [])],
    }


async def knowledge_worker_node(
    state: SupervisorState,
    runtime: Runtime[SupervisorContext],
) -> SupervisorState:
    ctx = runtime.context
    res = await knowledge_subgraph.ainvoke(
        {"message": state["message"]},
        context={
            "organization_id": ctx["organization_id"],
            "shop_id": ctx["shop_id"],
            "actor_roles": ctx.get("actor_roles") or [Role.OPERATOR],
            "session_factory": ctx["session_factory"],
            "settings": ctx.get("settings"),
            "on_step": ctx.get("on_step"),
        },
    )
    remaining: list[SupervisorDomain] = [
        w for w in (state.get("pending_workers") or []) if w != "knowledge"
    ]
    completed: list[SupervisorDomain] = [*list(state.get("completed_workers") or []), "knowledge"]
    return {
        "pending_workers": remaining,
        "completed_workers": completed,
        "knowledge": res.get("knowledge"),
        "facts": [*list(state.get("facts") or []), *list(res.get("facts") or [])],
        "suggestions": [*list(state.get("suggestions") or []), *list(res.get("suggestions") or [])],
        "tool_records": [*list(state.get("tool_records") or []), *list(res.get("tool_records") or [])],
        "tool_traces": [*list(state.get("tool_traces") or []), *list(res.get("tool_traces") or [])],
    }


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


async def synthesize_composite_node(
    state: SupervisorState,
    runtime: Runtime[SupervisorContext],
) -> SupervisorState:
    ctx = runtime.context
    on_delta = ctx.get("on_delta")
    delegated_agents = list(state.get("delegated_agents") or [])
    facts = _dedupe_preserve_order(list(state.get("facts") or []))
    suggestions = _dedupe_preserve_order(list(state.get("suggestions") or []))
    tool_traces = list(state.get("tool_traces") or [])
    tool_records = list(state.get("tool_records") or [])
    action_hints = list(state.get("action_hints") or [])
    analytics_report = state.get("analytics_report")

    if not suggestions:
        suggestions = [
            "以上结论由 Supervisor 协调多专职子图只读查询生成；如需变更价格、促销或发起退款，请另行确认提交人工审批。"
        ]

    headline = (
        f"{ctx['shop_name']} 跨领域协同分析（{' + '.join(delegated_agents)}）"
        if delegated_agents
        else f"{ctx['shop_name']} 多 Agent 协同分析"
    )
    methodology = (
        analytics_report.methodology
        if analytics_report is not None
        else "LangGraph Supervisor 调度多专职只读子图联合查询，仅读取本店及当前角色权限范围数据。"
    )
    data_window = (
        analytics_report.data_window
        if analytics_report is not None
        else f"基准业务日 {ctx['business_day'].isoformat()}"
    )

    deterministic_lines = [headline, "", "数据与规则事实："]
    deterministic_lines.extend(f"- {item}" for item in (facts or ["暂无跨领域命中数据。"]))
    deterministic_lines.append("")
    deterministic_lines.append("协同建议：")
    deterministic_lines.extend(f"- {item}" for item in suggestions)
    message_text = "\n".join(deterministic_lines)

    if bool(ctx.get("use_llm_synthesizer", False)):
        client_info = get_chat_client(ctx.get("settings"))
        if client_info is not None:
            client, _provider, _model = client_info
            prompt = [
                SystemMessage(
                    content=(
                        f"你是电商运营 Supervisor 汇总助手，当前店铺 {ctx['shop_name']}。\n"
                        "请严格基于以下已查实的「跨领域事实与建议」撰写简洁自然的中文综合汇报。\n"
                        "严禁编造任何未出现的数字、SKU、订单或文档编号，避免输出 # / ## 标题。"
                    )
                ),
                HumanMessage(content=f"用户问题：{state['message']}\n\n已查实素材：\n{message_text}"),
            ]
            try:
                if on_delta is not None and hasattr(client, "astream"):
                    parts: list[str] = []
                    async for chunk in client.astream(prompt):
                        piece = extract_chunk_text(chunk)
                        if piece:
                            parts.append(piece)
                            await _emit_delta(on_delta, piece)
                    if "".join(parts).strip():
                        message_text = "".join(parts).strip()
                else:
                    msg = await client.ainvoke(prompt)
                    raw = getattr(msg, "content", "")
                    if isinstance(raw, str) and raw.strip():
                        message_text = raw.strip()
            except Exception as exc:
                logger.warning("Supervisor LLM synthesizer degraded to deterministic summary: %s", type(exc).__name__)

    report = AnalyticsResearchReport(
        headline=headline,
        facts=facts,
        suggestions=suggestions,
        methodology=methodology,
        data_window=data_window,
        orchestration_mode="supervisor",
        delegated_agents=delegated_agents,
        tools_used=list(dict.fromkeys(t.tool_name for t in tool_traces)),
        tool_traces=tool_traces,
        action_hints=action_hints,
        isolation_notice=(
            "本跨领域分析由 LangGraph Supervisor 协调经营分析 / 售后风控 / 规则知识库专职子图"
            "基于本店只读结果联合生成，未修改任何价格、库存、订单或提交审批。"
        ),
    )
    answer = AgentAnswer(
        kind="analytics_report",
        message=message_text,
        tool_calls=len(tool_records),
        analytics_report=report,
        order_result=state.get("order_result"),
        knowledge=state.get("knowledge"),
        research_context=state.get("research_context"),
    )
    return {"answer": answer}


_builder = StateGraph(SupervisorState, context_schema=SupervisorContext)
_builder.add_node("supervisor_plan", supervisor_plan_node)
_builder.add_node("analytics_worker", analytics_worker_node)
_builder.add_node("aftersales_worker", aftersales_worker_node)
_builder.add_node("knowledge_worker", knowledge_worker_node)
_builder.add_node("synthesize_composite", synthesize_composite_node)
_builder.add_edge(START, "supervisor_plan")
_builder.add_conditional_edges(
    "supervisor_plan",
    _route_next_worker,
    {
        "analytics_worker": "analytics_worker",
        "aftersales_worker": "aftersales_worker",
        "knowledge_worker": "knowledge_worker",
        "synthesize_composite": "synthesize_composite",
    },
)
for _worker in ("analytics_worker", "aftersales_worker", "knowledge_worker"):
    _builder.add_conditional_edges(
        _worker,
        _route_next_worker,
        {
            "analytics_worker": "analytics_worker",
            "aftersales_worker": "aftersales_worker",
            "knowledge_worker": "knowledge_worker",
            "synthesize_composite": "synthesize_composite",
        },
    )
_builder.add_edge("synthesize_composite", END)

supervisor_graph = _builder.compile()


async def run_supervisor_orchestration(
    message: str,
    *,
    organization_id: int,
    shop_id: int,
    shop_name: str,
    business_day: date,
    timezone_name: str,
    actor_roles: list[Role],
    session_factory: async_sessionmaker[AsyncSession],
    settings: AppSettings | None = None,
    use_llm_synthesizer: bool = False,
    on_step: StepCallback | None = None,
    on_delta: DeltaCallback | None = None,
) -> tuple[AgentAnswer, list[ToolCallRecord]]:
    result = await supervisor_graph.ainvoke(
        {"message": message},
        context={
            "organization_id": organization_id,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "business_day": business_day,
            "timezone_name": timezone_name,
            "actor_roles": actor_roles,
            "session_factory": session_factory,
            "settings": settings,
            "use_llm_synthesizer": use_llm_synthesizer,
            "on_step": on_step,
            "on_delta": on_delta,
        },
    )
    return result["answer"], list(result.get("tool_records") or [])
