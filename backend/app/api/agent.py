import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import asdict
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpointer import PostgresCheckpointSaver
from app.agent.graph import compile_query_graph
from app.agent.llm_gateway import ModelUnavailable
from app.api.auth import AppConfig, Clock, Database, OperatorShop, SessionFactory, reject_cross_origin
from app.core.errors import AppError
from app.schemas.agent import (
    AgentAnswer,
    AgentQuery,
    AgentSessionCheckpointsResponse,
    AgentSessionDeleteResponse,
    AgentSessionDetail,
    AgentSessionRenameRequest,
    AgentSessionSummary,
)
from app.services import agent as agent_service
from app.services import agent_workflows

logger = logging.getLogger("commerce_agent.api.agent")
router = APIRouter(prefix="/api/shops/{shop_id}/agent", tags=["agent"])


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chunk_text(text: str, size: int = 16) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


def _extract_approval_trigger(answer: AgentAnswer) -> tuple[int, str, str, str] | None:
    if answer.kind == "promotion_submitted" and answer.submission is not None:
        return (
            answer.submission.approval_id,
            answer.submission.approval_no,
            "promotion",
            answer.submission.promotion_no,
        )
    if answer.kind == "refund_submitted" and answer.refund_submission is not None:
        return (
            answer.refund_submission.approval_id,
            answer.refund_submission.approval_no,
            "refund",
            answer.refund_submission.refund_no,
        )
    if answer.kind == "price_change_submitted" and answer.price_change_submission is not None:
        return (
            answer.price_change_submission.approval_id,
            answer.price_change_submission.approval_no,
            "price_change",
            answer.price_change_submission.request_no,
        )
    return None


async def _finalize_turn_post_actions(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    checkpointer: PostgresCheckpointSaver,
    is_new_session: bool,
    temp_thread_id: str,
    shop_id: int,
    session_id: int,
    task_id: int,
    actor_id: int,
    answer: AgentAnswer,
    llm_provider: str | None,
    settings: Any,
) -> None:
    if is_new_session:
        await checkpointer.arename_thread(
            temp_thread_id,
            agent_workflows.build_session_thread_id(shop_id, session_id),
        )
    answer.session_id = session_id
    answer.task_id = task_id
    await _maybe_start_approval_workflow(
        session_factory,
        shop_id=shop_id,
        session_id=session_id,
        task_id=task_id,
        actor_id=actor_id,
        answer=answer,
    )
    use_llm_mem = bool(
        llm_provider
        and llm_provider != "stub"
        and settings is not None
        and settings.active_llm_channel() is not None
    )
    try:
        answer.memory_summary = await agent_service.maybe_compress_session_memory(
            session_factory,
            session_id=session_id,
            settings=settings,
            use_llm=use_llm_mem,
        )
    except Exception:
        logger.warning("Failed to compress session memory for session_id=%s", session_id, exc_info=True)


async def _maybe_start_approval_workflow(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    session_id: int,
    task_id: int,
    actor_id: int,
    answer: AgentAnswer,
) -> None:
    trigger = _extract_approval_trigger(answer)
    if trigger is None:
        return
    approval_id, approval_no, resource_type, resource_no = trigger
    try:
        thread_id, wf_status = await agent_workflows.start_approval_hitl_workflow(
            session_factory,
            shop_id=shop_id,
            session_id=session_id,
            approval_id=approval_id,
            approval_no=approval_no,
            resource_type=resource_type,
            resource_no=resource_no,
            summary=answer.message,
            submitted_by_id=actor_id,
        )
        answer.workflow_thread_id = thread_id
        answer.workflow_status = wf_status
        async with session_factory.begin() as write_session:
            await agent_service.attach_workflow_to_latest_assistant_message(
                write_session,
                session_id=session_id,
                task_id=task_id,
                workflow_thread_id=thread_id,
                workflow_status=wf_status,
            )
    except Exception:
        logger.exception("Failed to start HITL approval workflow for approval_id=%s", approval_id)


@router.post("/query", dependencies=[Depends(reject_cross_origin)])
async def query_agent(
    payload: AgentQuery,
    shop: OperatorShop,
    session_factory: SessionFactory,
    settings: AppConfig,
    clock: Clock,
) -> AgentAnswer:
    # 1. 短只读会话校验历史 session 归属与跨店边界并读取沙箱动态业务日期，释放连接后再进入模型推理
    async with session_factory() as read_session:
        loaded = await agent_service.load_session_context(
            read_session,
            user_id=shop.user_id,
            shop_id=shop.id,
            session_id=payload.session_id,
        )
        business_day = await clock.resolve_business_date(read_session, shop.timezone)

    if loaded.cross_shop:
        return AgentAnswer(
            kind="unsupported",
            message="该会话属于另一家店铺，请切回原店铺继续操作，或在当前店铺新建会话。",
            session_id=loaded.session_id,
            tool_calls=0,
        )

    # 2. 无 DB 事务状态下运行 LangGraph 编排与 LLM 调用（启用 PostgresCheckpointSaver 持久化图状态）
    checkpointer = PostgresCheckpointSaver(session_factory)
    compiled_graph = compile_query_graph(checkpointer)
    is_new_session = loaded.session_id is None
    run_thread_id = (
        f"pending-{shop.id}-{shop.user_id}-{uuid4().hex}"
        if loaded.session_id is None
        else agent_workflows.build_session_thread_id(shop.id, loaded.session_id)
    )
    try:
        outcome = await compiled_graph.ainvoke(
            {
                "message": payload.message,
                "prior_context": loaded.prior_promotion,
                "pending_plan": loaded.pending_plan,
                "prior_refund_context": loaded.prior_refund,
                "pending_refund_plan": loaded.pending_refund_plan,
                "prior_price_change_context": loaded.prior_price_change,
                "pending_price_change_plan": loaded.pending_price_change_plan,
                "research_context": loaded.research_context,
            },
            config={"configurable": {"thread_id": run_thread_id}},
            context={
                "organization_id": shop.organization_id,
                "shop_id": shop.id,
                "shop_name": shop.name,
                "timezone_name": shop.timezone,
                "actor_id": shop.user_id,
                "actor_roles": shop.roles,
                "session_id": loaded.session_id,
                "business_day": business_day,
                "session_factory": session_factory,
                "settings": settings,
            },
        )
    except ModelUnavailable:
        if is_new_session:
            with suppress(Exception):
                await checkpointer.adelete_thread(run_thread_id)
        raise AppError(
            503,
            "MODEL_UNAVAILABLE",
            "模型服务暂时不可用，请稍后重试。",
            detail="Model temporarily unavailable",
        ) from None
    except Exception:
        if is_new_session:
            with suppress(Exception):
                await checkpointer.adelete_thread(run_thread_id)
        raise

    answer: AgentAnswer = outcome["answer"]
    tool_records = outcome.get("tool_records", [])
    task_type: str = outcome.get("task_type", answer.kind)

    # 3. 独立短事务落库会话、消息、任务与工具调用审计记录
    async with session_factory.begin() as write_session:
        session_id, task_id = await agent_service.record_turn(
            write_session,
            user_id=shop.user_id,
            shop_id=shop.id,
            session_id=loaded.session_id,
            user_message=payload.message,
            answer=answer,
            task_type=task_type,
            llm_provider=outcome.get("llm_provider"),
            model_name=outcome.get("model_name"),
            tool_calls=[asdict(record) for record in tool_records],
        )

    await _finalize_turn_post_actions(
        session_factory,
        checkpointer=checkpointer,
        is_new_session=is_new_session,
        temp_thread_id=run_thread_id,
        shop_id=shop.id,
        session_id=session_id,
        task_id=task_id,
        actor_id=shop.user_id,
        answer=answer,
        llm_provider=outcome.get("llm_provider"),
        settings=settings,
    )
    return answer


@router.post("/query/stream", dependencies=[Depends(reject_cross_origin)])
async def stream_query_agent(
    payload: AgentQuery,
    shop: OperatorShop,
    session_factory: SessionFactory,
    settings: AppConfig,
    clock: Clock,
) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        yield _format_sse(
            "step",
            {
                "step": "context",
                "title": "确认店铺和请求上下文",
                "detail": shop.name,
                "status": "running",
            },
        )

        async with session_factory() as read_session:
            loaded = await agent_service.load_session_context(
                read_session,
                user_id=shop.user_id,
                shop_id=shop.id,
                session_id=payload.session_id,
            )
            business_day = await clock.resolve_business_date(read_session, shop.timezone)

        yield _format_sse(
            "step",
            {
                "step": "context",
                "title": "确认店铺和请求上下文",
                "detail": shop.name,
                "status": "done",
            },
        )

        if loaded.cross_shop:
            cross_answer = AgentAnswer(
                kind="unsupported",
                message="该会话属于另一家店铺，请切回原店铺继续操作，或在当前店铺新建会话。",
                session_id=loaded.session_id,
                tool_calls=0,
            )
            for chunk in _chunk_text(cross_answer.message):
                yield _format_sse("delta", {"text": chunk})
            yield _format_sse("final", cross_answer.model_dump(mode="json"))
            return

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        emitted_delta = False
        synthesize_started = False

        async def _push_step(step_payload: dict[str, Any]) -> None:
            nonlocal synthesize_started
            if step_payload.get("step") == "synthesize":
                synthesize_started = True
            await queue.put(("step", step_payload))

        async def _push_delta(text: str) -> None:
            nonlocal emitted_delta, synthesize_started
            if not text:
                return
            if not synthesize_started:
                synthesize_started = True
                await queue.put((
                    "step",
                    {
                        "step": "synthesize",
                        "title": "组织回答与口径",
                        "detail": "正在流式生成回答",
                        "status": "running",
                    },
                ))
            emitted_delta = True
            await queue.put(("delta", {"text": text}))

        checkpointer = PostgresCheckpointSaver(session_factory)
        compiled_graph = compile_query_graph(checkpointer)
        is_new_session = loaded.session_id is None
        run_thread_id = (
            f"pending-{shop.id}-{shop.user_id}-{uuid4().hex}"
            if loaded.session_id is None
            else agent_workflows.build_session_thread_id(shop.id, loaded.session_id)
        )

        async def _run_graph() -> dict[str, Any]:
            try:
                return await compiled_graph.ainvoke(
                    {
                        "message": payload.message,
                        "prior_context": loaded.prior_promotion,
                        "pending_plan": loaded.pending_plan,
                        "prior_refund_context": loaded.prior_refund,
                        "pending_refund_plan": loaded.pending_refund_plan,
                        "prior_price_change_context": loaded.prior_price_change,
                        "pending_price_change_plan": loaded.pending_price_change_plan,
                        "research_context": loaded.research_context,
                    },
                    config={"configurable": {"thread_id": run_thread_id}},
                    context={
                        "organization_id": shop.organization_id,
                        "shop_id": shop.id,
                        "shop_name": shop.name,
                        "timezone_name": shop.timezone,
                        "actor_id": shop.user_id,
                        "actor_roles": shop.roles,
                        "session_id": loaded.session_id,
                        "business_day": business_day,
                        "session_factory": session_factory,
                        "settings": settings,
                        "on_step": _push_step,
                        "on_delta": _push_delta,
                    },
                )
            finally:
                await queue.put(None)

        graph_task = asyncio.create_task(_run_graph())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, event_payload = item
                yield _format_sse(event_name, event_payload)

            try:
                outcome = await graph_task
            except ModelUnavailable:
                if is_new_session:
                    with suppress(Exception):
                        await checkpointer.adelete_thread(run_thread_id)
                yield _format_sse(
                    "error",
                    {
                        "code": "MODEL_UNAVAILABLE",
                        "message": "模型服务暂时不可用，请稍后重试。",
                    },
                )
                return

            answer: AgentAnswer = outcome["answer"]
            tool_records = outcome.get("tool_records", [])
            task_type: str = outcome.get("task_type", answer.kind)

            if not emitted_delta:
                if not synthesize_started:
                    yield _format_sse(
                        "step",
                        {
                            "step": "synthesize",
                            "title": "组织回答与口径",
                            "detail": "正在整理结构化结果",
                            "status": "running",
                        },
                    )
                for chunk in _chunk_text(answer.message):
                    yield _format_sse("delta", {"text": chunk})
                    await asyncio.sleep(0)

            async with session_factory.begin() as write_session:
                session_id, task_id = await agent_service.record_turn(
                    write_session,
                    user_id=shop.user_id,
                    shop_id=shop.id,
                    session_id=loaded.session_id,
                    user_message=payload.message,
                    answer=answer,
                    task_type=task_type,
                    llm_provider=outcome.get("llm_provider"),
                    model_name=outcome.get("model_name"),
                    tool_calls=[asdict(record) for record in tool_records],
                )

            await _finalize_turn_post_actions(
                session_factory,
                checkpointer=checkpointer,
                is_new_session=is_new_session,
                temp_thread_id=run_thread_id,
                shop_id=shop.id,
                session_id=session_id,
                task_id=task_id,
                actor_id=shop.user_id,
                answer=answer,
                llm_provider=outcome.get("llm_provider"),
                settings=settings,
            )
            yield _format_sse(
                "step",
                {
                    "step": "synthesize",
                    "title": "组织回答与口径",
                    "detail": f"任务 T-{task_id}",
                    "status": "done",
                },
            )
            yield _format_sse("final", answer.model_dump(mode="json"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield _format_sse(
                "error",
                {
                    "code": "AGENT_STREAM_FAILED",
                    "message": f"流式处理异常：{type(exc).__name__}",
                },
            )
        finally:
            if not graph_task.done():
                graph_task.cancel()
                with suppress(BaseException):
                    await graph_task

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions")
async def list_agent_sessions(
    shop: OperatorShop,
    session: Database,
    limit: int = Query(default=30, ge=1, le=100),
) -> list[AgentSessionSummary]:
    return await agent_service.list_sessions(
        session,
        user_id=shop.user_id,
        shop_id=shop.id,
        limit=limit,
    )


@router.get("/sessions/{session_id}")
async def get_agent_session(
    session_id: int,
    shop: OperatorShop,
    session: Database,
) -> AgentSessionDetail:
    return await agent_service.get_session_detail(
        session,
        user_id=shop.user_id,
        shop_id=shop.id,
        session_id=session_id,
    )


@router.patch("/sessions/{session_id}", dependencies=[Depends(reject_cross_origin)])
async def rename_agent_session(
    session_id: int,
    payload: AgentSessionRenameRequest,
    shop: OperatorShop,
    session: Database,
) -> AgentSessionSummary:
    return await agent_service.rename_session(
        session,
        user_id=shop.user_id,
        shop_id=shop.id,
        session_id=session_id,
        title=payload.title,
    )


@router.delete("/sessions/{session_id}", dependencies=[Depends(reject_cross_origin)])
async def delete_agent_session(
    session_id: int,
    shop: OperatorShop,
    session: Database,
) -> AgentSessionDeleteResponse:
    return await agent_service.delete_session(
        session,
        user_id=shop.user_id,
        shop_id=shop.id,
        session_id=session_id,
    )


@router.get("/sessions/{session_id}/checkpoints")
async def get_agent_session_checkpoints(
    session_id: int,
    shop: OperatorShop,
    session_factory: SessionFactory,
    limit: int = Query(default=30, ge=1, le=100),
) -> AgentSessionCheckpointsResponse:
    async with session_factory() as read_session:
        return await agent_workflows.list_session_checkpoints(
            read_session,
            session_factory,
            user_id=shop.user_id,
            shop_id=shop.id,
            session_id=session_id,
            limit=limit,
        )
