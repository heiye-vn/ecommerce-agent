import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.agent.graph import query_graph
from app.agent.llm_gateway import ModelUnavailable
from app.api.auth import AppConfig, Clock, Database, OperatorShop, SessionFactory, reject_cross_origin
from app.core.errors import AppError
from app.schemas.agent import (
    AgentAnswer,
    AgentQuery,
    AgentSessionDeleteResponse,
    AgentSessionDetail,
    AgentSessionRenameRequest,
    AgentSessionSummary,
)
from app.services import agent as agent_service

router = APIRouter(prefix="/api/shops/{shop_id}/agent", tags=["agent"])


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chunk_text(text: str, size: int = 16) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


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

    # 2. 无 DB 事务状态下运行 LangGraph 编排与 LLM 调用（内部工具按需申请短连接）
    try:
        outcome = await query_graph.ainvoke(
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
        raise AppError(
            503,
            "MODEL_UNAVAILABLE",
            "模型服务暂时不可用，请稍后重试。",
            detail="Model temporarily unavailable",
        ) from None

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

    answer.session_id = session_id
    answer.task_id = task_id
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

        async def _run_graph() -> dict[str, Any]:
            try:
                return await query_graph.ainvoke(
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

            answer.session_id = session_id
            answer.task_id = task_id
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
