from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.memory import (
    DEFAULT_SLIDING_WINDOW_MESSAGES,
    DEFAULT_SUMMARIZE_THRESHOLD_MESSAGES,
    build_incremental_memory_summary,
)
from app.core.config import AppSettings
from app.core.errors import AppError
from app.core.telemetry import get_trace_id
from app.models.agent import (
    AgentApprovalWorkflow,
    AgentMessage,
    AgentSession,
    AgentTask,
    AgentToolCall,
    LangGraphCheckpoint,
    LangGraphCheckpointWrite,
)
from app.schemas.agent import (
    AgentAnswer,
    AgentSessionDeleteResponse,
    AgentSessionDetail,
    AgentSessionMessageItem,
    AgentSessionSummary,
    ConversationMemorySummary,
    PendingPriceChangePlan,
    PendingPromotionPlan,
    PendingRefundPlan,
    PriceChangeContext,
    PromotionContext,
    RefundContext,
    ResearchContext,
)


@dataclass(frozen=True)
class LoadedSessionContext:
    session_id: int | None
    prior_promotion: PromotionContext | None
    pending_plan: PendingPromotionPlan | None = None
    prior_refund: RefundContext | None = None
    pending_refund_plan: PendingRefundPlan | None = None
    prior_price_change: PriceChangeContext | None = None
    pending_price_change_plan: PendingPriceChangePlan | None = None
    research_context: ResearchContext | None = None
    memory_summary: ConversationMemorySummary | None = None
    cross_shop: bool = False


def _extract_memory_summary(context_json: dict[str, Any] | None) -> ConversationMemorySummary | None:
    if not context_json or "memory_summary" not in context_json:
        return None
    raw = context_json.get("memory_summary")
    if not isinstance(raw, dict):
        return None
    try:
        return ConversationMemorySummary.model_validate(raw)
    except Exception:
        return None


async def load_session_context(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int | None,
) -> LoadedSessionContext:
    if session_id is None:
        return LoadedSessionContext(session_id=None, prior_promotion=None)

    agent_session = await session.scalar(select(AgentSession).where(AgentSession.id == session_id))
    if agent_session is None:
        raise AppError(
            404,
            "AGENT_SESSION_NOT_FOUND",
            "未找到对应的会话，请新建会话后重试。",
            detail="Agent session not found",
        )
    if agent_session.user_id != user_id:
        raise AppError(
            403,
            "AGENT_SESSION_DENIED",
            "无权访问该会话。",
            detail="Agent session access denied",
        )
    if agent_session.shop_id != shop_id:
        return LoadedSessionContext(
            session_id=agent_session.id,
            prior_promotion=None,
            cross_shop=True,
        )

    prior_promotion: PromotionContext | None = None
    pending_plan: PendingPromotionPlan | None = None
    prior_refund: RefundContext | None = None
    pending_refund_plan: PendingRefundPlan | None = None
    prior_price_change: PriceChangeContext | None = None
    pending_price_change_plan: PendingPriceChangePlan | None = None
    research_context: ResearchContext | None = None
    if agent_session.context_json:
        if "promotion_context" in agent_session.context_json:
            prior_promotion = PromotionContext.model_validate(
                agent_session.context_json["promotion_context"]
            )
        if "pending_plan" in agent_session.context_json:
            pending_plan = PendingPromotionPlan.model_validate(
                agent_session.context_json["pending_plan"]
            )
        if "refund_context" in agent_session.context_json:
            prior_refund = RefundContext.model_validate(
                agent_session.context_json["refund_context"]
            )
        if "pending_refund_plan" in agent_session.context_json:
            pending_refund_plan = PendingRefundPlan.model_validate(
                agent_session.context_json["pending_refund_plan"]
            )
        if "price_change_context" in agent_session.context_json:
            prior_price_change = PriceChangeContext.model_validate(
                agent_session.context_json["price_change_context"]
            )
        if "pending_price_change_plan" in agent_session.context_json:
            pending_price_change_plan = PendingPriceChangePlan.model_validate(
                agent_session.context_json["pending_price_change_plan"]
            )
        if "research_context" in agent_session.context_json:
            try:
                research_context = ResearchContext.model_validate(
                    agent_session.context_json["research_context"]
                )
            except Exception:
                research_context = None
    memory_summary = _extract_memory_summary(agent_session.context_json)
    return LoadedSessionContext(
        session_id=agent_session.id,
        prior_promotion=prior_promotion,
        pending_plan=pending_plan,
        prior_refund=prior_refund,
        pending_refund_plan=pending_refund_plan,
        prior_price_change=prior_price_change,
        pending_price_change_plan=pending_price_change_plan,
        research_context=research_context,
        memory_summary=memory_summary,
    )


async def record_turn(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int | None,
    user_message: str,
    answer: AgentAnswer,
    task_type: str,
    llm_provider: str | None,
    model_name: str | None,
    tool_calls: list[dict[str, Any]],
) -> tuple[int, int]:
    agent_session: AgentSession | None = None
    if session_id is not None:
        agent_session = await session.scalar(
            select(AgentSession).where(
                AgentSession.id == session_id,
                AgentSession.user_id == user_id,
                AgentSession.shop_id == shop_id,
            )
        )
    if agent_session is None:
        title = user_message[:80]
        agent_session = AgentSession(user_id=user_id, shop_id=shop_id, title=title)
        session.add(agent_session)
        await session.flush()

    next_context: dict[str, Any] = {}
    if answer.promotion_context is not None:
        next_context["promotion_context"] = answer.promotion_context.model_dump(mode="json")
    if answer.pending_plan is not None:
        next_context["pending_plan"] = answer.pending_plan.model_dump(mode="json")
    if answer.refund_context is not None:
        next_context["refund_context"] = answer.refund_context.model_dump(mode="json")
    if answer.pending_refund_plan is not None:
        next_context["pending_refund_plan"] = answer.pending_refund_plan.model_dump(mode="json")
    if answer.price_change_context is not None:
        next_context["price_change_context"] = answer.price_change_context.model_dump(mode="json")
    if answer.pending_price_change_plan is not None:
        next_context["pending_price_change_plan"] = answer.pending_price_change_plan.model_dump(mode="json")
    if answer.research_context is not None:
        next_context["research_context"] = answer.research_context.model_dump(mode="json")
    existing_memory = (agent_session.context_json or {}).get("memory_summary")
    if isinstance(existing_memory, dict):
        next_context["memory_summary"] = existing_memory
    agent_session.context_json = next_context or None
    agent_session.updated_at = datetime.now(UTC)

    plan_payload: dict[str, Any] | None = None
    if answer.submission is not None:
        plan_payload = answer.submission.model_dump(mode="json")
    elif answer.refund_submission is not None:
        plan_payload = answer.refund_submission.model_dump(mode="json")
    elif answer.price_change_submission is not None:
        plan_payload = answer.price_change_submission.model_dump(mode="json")
    elif answer.promotion is not None:
        plan_payload = answer.promotion.model_dump(mode="json")
    elif answer.price_change is not None:
        plan_payload = answer.price_change.model_dump(mode="json")
    elif answer.refund is not None:
        plan_payload = answer.refund.model_dump(mode="json")
    elif answer.order_result is not None:
        plan_payload = answer.order_result.model_dump(mode="json")
    elif answer.knowledge is not None:
        plan_payload = answer.knowledge.model_dump(mode="json")
    elif answer.analytics_report is not None:
        plan_payload = answer.analytics_report.model_dump(mode="json")
    elif answer.sales is not None:
        plan_payload = answer.sales.model_dump(mode="json")

    task = AgentTask(
        session_id=agent_session.id,
        task_type=task_type,
        status=answer.kind,
        llm_provider=llm_provider,
        model_name=model_name,
        trace_id=get_trace_id(),
        input_json={"message": user_message},
        plan_json=plan_payload,
    )
    session.add(task)
    await session.flush()

    answer_snapshot = answer.model_copy(update={"session_id": agent_session.id, "task_id": task.id})
    session.add_all([
        AgentMessage(session_id=agent_session.id, role="user", content=user_message),
        AgentMessage(
            session_id=agent_session.id,
            role="assistant",
            content=answer.message,
            metadata_json={
                "kind": answer.kind,
                "tool_calls": answer.tool_calls,
                "task_id": task.id,
                "answer": answer_snapshot.model_dump(mode="json", exclude_none=True),
            },
        ),
    ])

    for call in tool_calls:
        session.add(
            AgentToolCall(
                task_id=task.id,
                tool_name=call["tool_name"],
                request_json=call.get("request_json"),
                response_summary=call.get("response_summary"),
                status=call["status"],
                error=call.get("error"),
                duration_ms=call.get("duration_ms"),
            )
        )
    await session.flush()
    return agent_session.id, task.id


async def attach_workflow_to_latest_assistant_message(
    session: AsyncSession,
    *,
    session_id: int,
    task_id: int,
    workflow_thread_id: str,
    workflow_status: Literal["interrupted", "resumed_approved", "resumed_rejected", "cancelled"],
) -> None:
    msg = await session.scalar(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.role == "assistant")
        .order_by(AgentMessage.id.desc())
        .limit(1)
    )
    if msg is None or not isinstance(msg.metadata_json, dict):
        return
    if msg.metadata_json.get("task_id") != task_id:
        return
    updated_meta = dict(msg.metadata_json)
    raw_answer = updated_meta.get("answer")
    if isinstance(raw_answer, dict):
        next_answer = dict(raw_answer)
        next_answer["workflow_thread_id"] = workflow_thread_id
        next_answer["workflow_status"] = workflow_status
        updated_meta["answer"] = next_answer
    msg.metadata_json = updated_meta
    await session.flush()


async def maybe_compress_session_memory(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: int,
    settings: AppSettings | None = None,
    window_size: int = DEFAULT_SLIDING_WINDOW_MESSAGES,
    threshold: int = DEFAULT_SUMMARIZE_THRESHOLD_MESSAGES,
    use_llm: bool = False,
) -> ConversationMemorySummary | None:
    """长对话 Sliding Window 增量摘要压缩：严守短读 -> 事务外摘要 -> 短写。"""
    async with session_factory() as read_session:
        agent_session = await read_session.scalar(
            select(AgentSession).where(AgentSession.id == session_id)
        )
        if agent_session is None:
            return None
        existing_summary = _extract_memory_summary(agent_session.context_json)
        rows = list(
            await read_session.scalars(
                select(AgentMessage)
                .where(AgentMessage.session_id == session_id)
                .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
            )
        )

    total_messages = len(rows)
    if total_messages <= threshold or total_messages <= window_size:
        return existing_summary

    target_summarized_count = total_messages - window_size
    already_summarized = existing_summary.summarized_message_count if existing_summary else 0
    if target_summarized_count <= already_summarized:
        return existing_summary

    overflow_slice = [
        (msg.role, msg.content) for msg in rows[already_summarized:target_summarized_count]
    ]
    new_summary = await build_incremental_memory_summary(
        existing_summary=existing_summary,
        overflow_messages=overflow_slice,
        total_summarized_count=target_summarized_count,
        window_size=window_size,
        settings=settings,
        use_llm=use_llm,
    )

    async with session_factory.begin() as write_session:
        locked_session = await write_session.scalar(
            select(AgentSession).where(AgentSession.id == session_id).with_for_update()
        )
        if locked_session is None:
            return new_summary
        next_context = dict(locked_session.context_json or {})
        next_context["memory_summary"] = new_summary.model_dump(mode="json")
        locked_session.context_json = next_context
    return new_summary


def _extract_session_flags(
    context_json: dict[str, Any] | None,
) -> tuple[bool, Literal["promotion", "refund", "price_change"] | None]:
    if not context_json:
        return False, None
    has_pending = any(
        key in context_json
        for key in ("pending_plan", "pending_refund_plan", "pending_price_change_plan")
    )
    awaiting: Literal["promotion", "refund", "price_change"] | None = None
    if "price_change_context" in context_json and "pending_price_change_plan" not in context_json:
        awaiting = "price_change"
    elif "refund_context" in context_json and "pending_refund_plan" not in context_json:
        awaiting = "refund"
    elif "promotion_context" in context_json and "pending_plan" not in context_json:
        awaiting = "promotion"
    return has_pending, awaiting


async def _require_owned_session(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int,
) -> AgentSession:
    agent_session = await session.scalar(select(AgentSession).where(AgentSession.id == session_id))
    if agent_session is None:
        raise AppError(
            404,
            "AGENT_SESSION_NOT_FOUND",
            "未找到对应的会话，请新建会话后重试。",
            detail="Agent session not found",
        )
    if agent_session.user_id != user_id or agent_session.shop_id != shop_id:
        raise AppError(
            403,
            "AGENT_SESSION_DENIED",
            "无权访问该会话或该会话属于其他店铺。",
            detail="Agent session access denied",
        )
    return agent_session


def _restore_message_answer(
    msg: AgentMessage,
    *,
    session_id: int,
) -> AgentAnswer | None:
    if msg.role != "assistant":
        return None
    meta = msg.metadata_json or {}
    raw_answer = meta.get("answer")
    if isinstance(raw_answer, dict):
        try:
            restored = AgentAnswer.model_validate(raw_answer)
            if restored.session_id is None:
                restored = restored.model_copy(update={"session_id": session_id})
            return restored
        except Exception:
            pass
    raw_kind = meta.get("kind")
    if isinstance(raw_kind, str):
        try:
            raw_task_id = meta.get("task_id")
            raw_tool_calls = meta.get("tool_calls", 0)
            return AgentAnswer.model_validate({
                "kind": raw_kind,
                "message": msg.content,
                "session_id": session_id,
                "task_id": raw_task_id if isinstance(raw_task_id, int) else None,
                "tool_calls": int(raw_tool_calls) if isinstance(raw_tool_calls, int) else 0,
            })
        except Exception:
            return None
    return None


async def list_sessions(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    limit: int = 30,
) -> list[AgentSessionSummary]:
    sessions = list(
        await session.scalars(
            select(AgentSession)
            .where(AgentSession.user_id == user_id, AgentSession.shop_id == shop_id)
            .order_by(AgentSession.updated_at.desc(), AgentSession.id.desc())
            .limit(limit)
        )
    )
    if not sessions:
        return []

    session_ids = [item.id for item in sessions]
    count_rows = (
        await session.execute(
            select(AgentMessage.session_id, func.count(AgentMessage.id))
            .where(AgentMessage.session_id.in_(session_ids))
            .group_by(AgentMessage.session_id)
        )
    ).all()
    counts_by_session: dict[int, int] = {row[0]: int(row[1]) for row in count_rows}

    assistant_rows = list(
        await session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id.in_(session_ids), AgentMessage.role == "assistant")
            .order_by(AgentMessage.session_id.asc(), AgentMessage.created_at.desc(), AgentMessage.id.desc())
        )
    )
    last_kind_by_session: dict[int, str] = {}
    for msg in assistant_rows:
        if msg.session_id in last_kind_by_session:
            continue
        meta = msg.metadata_json or {}
        kind_val = meta.get("kind")
        if isinstance(kind_val, str):
            last_kind_by_session[msg.session_id] = kind_val

    interrupted_rows = (
        await session.execute(
            select(AgentApprovalWorkflow.session_id, func.count(AgentApprovalWorkflow.id))
            .where(
                AgentApprovalWorkflow.session_id.in_(session_ids),
                AgentApprovalWorkflow.status == "interrupted",
            )
            .group_by(AgentApprovalWorkflow.session_id)
        )
    ).all()
    interrupted_by_session: dict[int, int] = {row[0]: int(row[1]) for row in interrupted_rows}

    summaries: list[AgentSessionSummary] = []
    for item in sessions:
        has_pending, awaiting = _extract_session_flags(item.context_json)
        summaries.append(
            AgentSessionSummary(
                id=item.id,
                shop_id=item.shop_id,
                title=item.title or f"会话 #{item.id}",
                message_count=counts_by_session.get(item.id, 0),
                last_kind=last_kind_by_session.get(item.id),
                has_pending_plan=has_pending,
                awaiting_follow_up=awaiting,
                interrupted_workflows=interrupted_by_session.get(item.id, 0),
                memory_summary=_extract_memory_summary(item.context_json),
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
        )
    return summaries


async def get_session_detail(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int,
) -> AgentSessionDetail:
    agent_session = await _require_owned_session(
        session,
        user_id=user_id,
        shop_id=shop_id,
        session_id=session_id,
    )
    rows = list(
        await session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == agent_session.id)
            .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
        )
    )
    has_pending, awaiting = _extract_session_flags(agent_session.context_json)
    interrupted_count = int(
        (
            await session.scalar(
                select(func.count(AgentApprovalWorkflow.id)).where(
                    AgentApprovalWorkflow.session_id == agent_session.id,
                    AgentApprovalWorkflow.status == "interrupted",
                )
            )
        )
        or 0
    )
    items = [
        AgentSessionMessageItem(
            id=msg.id,
            role="user" if msg.role == "user" else "assistant",
            content=msg.content,
            created_at=msg.created_at,
            answer=_restore_message_answer(msg, session_id=agent_session.id),
        )
        for msg in rows
    ]
    return AgentSessionDetail(
        id=agent_session.id,
        shop_id=agent_session.shop_id,
        title=agent_session.title or f"会话 #{agent_session.id}",
        has_pending_plan=has_pending,
        awaiting_follow_up=awaiting,
        interrupted_workflows=interrupted_count,
        memory_summary=_extract_memory_summary(agent_session.context_json),
        created_at=agent_session.created_at,
        updated_at=agent_session.updated_at,
        messages=items,
    )


async def rename_session(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int,
    title: str,
) -> AgentSessionSummary:
    agent_session = await _require_owned_session(
        session,
        user_id=user_id,
        shop_id=shop_id,
        session_id=session_id,
    )
    agent_session.title = title.strip()
    agent_session.updated_at = datetime.now(UTC)
    await session.flush()

    msg_count = int(
        (
            await session.scalar(
                select(func.count(AgentMessage.id)).where(AgentMessage.session_id == agent_session.id)
            )
        )
        or 0
    )
    last_assistant = await session.scalar(
        select(AgentMessage)
        .where(AgentMessage.session_id == agent_session.id, AgentMessage.role == "assistant")
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
        .limit(1)
    )
    last_kind: str | None = None
    if last_assistant and isinstance(last_assistant.metadata_json, dict):
        raw_kind = last_assistant.metadata_json.get("kind")
        if isinstance(raw_kind, str):
            last_kind = raw_kind

    has_pending, awaiting = _extract_session_flags(agent_session.context_json)
    interrupted_count = int(
        (
            await session.scalar(
                select(func.count(AgentApprovalWorkflow.id)).where(
                    AgentApprovalWorkflow.session_id == agent_session.id,
                    AgentApprovalWorkflow.status == "interrupted",
                )
            )
        )
        or 0
    )
    return AgentSessionSummary(
        id=agent_session.id,
        shop_id=agent_session.shop_id,
        title=agent_session.title or f"会话 #{agent_session.id}",
        message_count=msg_count,
        last_kind=last_kind,
        has_pending_plan=has_pending,
        awaiting_follow_up=awaiting,
        interrupted_workflows=interrupted_count,
        memory_summary=_extract_memory_summary(agent_session.context_json),
        created_at=agent_session.created_at,
        updated_at=agent_session.updated_at,
    )


async def delete_session(
    session: AsyncSession,
    *,
    user_id: int,
    shop_id: int,
    session_id: int,
) -> AgentSessionDeleteResponse:
    agent_session = await _require_owned_session(
        session,
        user_id=user_id,
        shop_id=shop_id,
        session_id=session_id,
    )
    wf_threads = list(
        await session.scalars(
            select(AgentApprovalWorkflow.thread_id).where(
                AgentApprovalWorkflow.session_id == agent_session.id
            )
        )
    )
    thread_ids = [f"shop-{shop_id}-session-{agent_session.id}", *wf_threads]
    from sqlalchemy import delete

    await session.execute(
        delete(LangGraphCheckpointWrite).where(LangGraphCheckpointWrite.thread_id.in_(thread_ids))
    )
    await session.execute(
        delete(LangGraphCheckpoint).where(LangGraphCheckpoint.thread_id.in_(thread_ids))
    )
    await session.delete(agent_session)
    await session.flush()
    return AgentSessionDeleteResponse(deleted=True, session_id=session_id)
