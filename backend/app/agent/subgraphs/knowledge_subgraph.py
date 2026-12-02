import inspect
from typing import Any, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.mcp_bridge import search_knowledge_via_transport
from app.agent.research import StepCallback
from app.agent.tools import ToolCallRecord
from app.core.config import AppSettings
from app.models.org import Role
from app.schemas.agent import KnowledgeQaResult, ResearchToolTraceItem


class KnowledgeSubgraphState(TypedDict, total=False):
    message: str
    knowledge: KnowledgeQaResult | None
    facts: list[str]
    suggestions: list[str]
    tool_records: list[ToolCallRecord]
    tool_traces: list[ResearchToolTraceItem]


class KnowledgeSubgraphContext(TypedDict):
    organization_id: int
    shop_id: int
    actor_roles: list[Role]
    session_factory: async_sessionmaker[AsyncSession]
    settings: AppSettings | None
    on_step: NotRequired[StepCallback | None]


async def _emit(cb: StepCallback | None, payload: dict[str, Any]) -> None:
    if cb is None:
        return
    outcome = cb(payload)
    if inspect.isawaitable(outcome):
        await outcome


async def retrieve_rules_node(
    state: KnowledgeSubgraphState,
    runtime: Runtime[KnowledgeSubgraphContext],
) -> KnowledgeSubgraphState:
    ctx = runtime.context
    on_step = ctx.get("on_step")
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "knowledge_subgraph",
            "title": "委派规则知识库子图（RBAC 混合检索）",
            "status": "running",
        },
    )

    qa_result, record = await search_knowledge_via_transport(
        ctx["session_factory"],
        organization_id=ctx["organization_id"],
        shop_id=ctx["shop_id"],
        actor_roles=ctx.get("actor_roles") or [Role.OPERATOR],
        query=state["message"],
        settings=ctx.get("settings"),
        top_n=4,
    )
    facts: list[str] = []
    suggestions: list[str] = []
    if qa_result.citations:
        facts.append(f"规则知识库共检索到 {len(qa_result.citations)} 条当前角色可见的合规依据：")
        for cite in qa_result.citations[:3]:
            facts.append(
                f"《{cite.title}》（{cite.doc_no} · {cite.section_title} · {cite.page_label}）：{cite.excerpt}"
            )
        suggestions.append("所有促销排期、调价与退款送审动作均须满足上述规则条款并通过人工审批闭环。")
    else:
        facts.append("知识库中暂未命中当前角色权限可见的相关制度条款。")

    trace = ResearchToolTraceItem(
        tool_name="search_knowledge",
        label="规则知识库混合检索",
        summary=f"命中 {len(qa_result.citations)} 条条款",
        duration_ms=record.duration_ms,
        status="failed" if record.status == "failed" else "succeeded",
    )
    await _emit(
        on_step,
        {
            "step": "subgraph",
            "tool_name": "knowledge_subgraph",
            "title": "委派规则知识库子图（RBAC 混合检索）",
            "detail": trace.summary,
            "status": "done",
        },
    )
    return {
        "knowledge": qa_result,
        "facts": facts,
        "suggestions": suggestions,
        "tool_records": [record],
        "tool_traces": [trace],
    }


_builder = StateGraph(KnowledgeSubgraphState, context_schema=KnowledgeSubgraphContext)
_builder.add_node("retrieve_rules", retrieve_rules_node)
_builder.add_edge(START, "retrieve_rules")
_builder.add_edge("retrieve_rules", END)
knowledge_subgraph = _builder.compile()
