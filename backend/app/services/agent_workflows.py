import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.types import Command, Interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpointer import PostgresCheckpointSaver
from app.agent.graph import compile_query_graph
from app.agent.hitl_approval import compile_approval_workflow_graph
from app.core.errors import AppError
from app.models.agent import (
    AgentApprovalWorkflow,
    AgentMessage,
    AgentSession,
    LangGraphCheckpoint,
)
from app.schemas.agent import (
    AgentAnswer,
    AgentSessionCheckpointsResponse,
    ApprovalResolutionSummary,
    ApprovalWorkflowTrace,
    CheckpointStepItem,
)
from app.schemas.approvals import ApprovalDecisionResponse

logger = logging.getLogger("commerce_agent.workflows")
_IDEMPOTENCY_SESSION_RE = re.compile(r"^agent-session-(\d+)-(?:plan|refund|price)-")


def build_session_thread_id(shop_id: int, session_id: int) -> str:
    return f"shop-{shop_id}-session-{session_id}"


def build_approval_thread_id(shop_id: int, session_id: int, approval_id: int) -> str:
    return f"shop-{shop_id}-session-{session_id}-approval-{approval_id}"


def parse_agent_session_id_from_idempotency_key(idempotency_key: str | None) -> int | None:
    if not idempotency_key:
        return None
    matched = _IDEMPOTENCY_SESSION_RE.match(idempotency_key.strip())
    if matched is None:
        return None
    try:
        parsed = int(matched.group(1))
    except ValueError:
        return None
    return parsed if 0 < parsed <= 2_147_483_647 else None


def _extract_interrupt_dict(outcome: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    raw_interrupts = outcome.get("__interrupt__")
    if isinstance(raw_interrupts, (list, tuple)) and raw_interrupts:
        first = raw_interrupts[0]
        if isinstance(first, Interrupt) and isinstance(first.value, dict):
            return {str(k): v for k, v in first.value.items()}
        if isinstance(first, dict):
            val = first.get("value")
            if isinstance(val, dict):
                return {str(k): v for k, v in val.items()}
    return fallback


async def start_approval_hitl_workflow(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    session_id: int,
    approval_id: int,
    approval_no: str,
    resource_type: str,
    resource_no: str,
    summary: str,
    submitted_by_id: int,
) -> tuple[str, Literal["interrupted", "resumed_approved", "resumed_rejected", "cancelled"]]:
    async with session_factory() as check_session:
        owned = await check_session.scalar(
            select(AgentSession.id).where(
                AgentSession.id == session_id,
                AgentSession.shop_id == shop_id,
                AgentSession.user_id == submitted_by_id,
            )
        )
        if owned is None:
            raise AppError(
                403,
                "AGENT_SESSION_DENIED",
                "无权将该审批关联到指定会话。",
                detail="Agent session not owned by actor/shop",
            )
        existing = await check_session.scalar(
            select(AgentApprovalWorkflow).where(AgentApprovalWorkflow.approval_id == approval_id)
        )
        if existing is not None:
            return existing.thread_id, existing.status  # type: ignore[return-value]

    thread_id = build_approval_thread_id(shop_id, session_id, approval_id)
    checkpointer = PostgresCheckpointSaver(session_factory)
    wf_graph = compile_approval_workflow_graph(checkpointer)
    fallback_payload = {
        "approval_id": approval_id,
        "approval_no": approval_no,
        "resource_type": resource_type,
        "resource_no": resource_no,
        "summary": summary,
    }
    outcome = await wf_graph.ainvoke(
        {
            "shop_id": shop_id,
            "session_id": session_id,
            "approval_id": approval_id,
            "approval_no": approval_no,
            "resource_type": resource_type,
            "resource_no": resource_no,
            "summary": summary,
            "submitted_by_id": submitted_by_id,
        },
        config={"configurable": {"thread_id": thread_id}},
    )
    interrupt_payload = _extract_interrupt_dict(outcome, fallback_payload)

    async with session_factory.begin() as write_session:
        again = await write_session.scalar(
            select(AgentApprovalWorkflow).where(AgentApprovalWorkflow.approval_id == approval_id)
        )
        if again is not None:
            return again.thread_id, again.status  # type: ignore[return-value]
        write_session.add(
            AgentApprovalWorkflow(
                shop_id=shop_id,
                session_id=session_id,
                approval_id=approval_id,
                approval_no=approval_no,
                resource_type=resource_type,
                thread_id=thread_id,
                status="interrupted",
                interrupt_payload_json=interrupt_payload,
            )
        )
    return thread_id, "interrupted"


async def resume_approval_hitl_workflow(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    approval_id: int,
    decision: Literal["approved", "rejected"],
    approver_name: str,
    decision_comment: str | None,
    execution_status: str | None,
    execution_message: str,
    job_no: str | None = None,
) -> tuple[int | None, str | None]:
    async with session_factory() as read_session:
        wf_row = await read_session.scalar(
            select(AgentApprovalWorkflow).where(
                AgentApprovalWorkflow.shop_id == shop_id,
                AgentApprovalWorkflow.approval_id == approval_id,
            )
        )
    if wf_row is None or wf_row.status != "interrupted":
        return None, None

    resume_payload: dict[str, Any] = {
        "decision": decision,
        "approver_name": approver_name,
        "decision_comment": decision_comment,
        "execution_status": execution_status,
        "execution_message": execution_message,
        "job_no": job_no,
    }
    checkpointer = PostgresCheckpointSaver(session_factory)
    wf_graph = compile_approval_workflow_graph(checkpointer)
    outcome = await wf_graph.ainvoke(
        Command(resume=resume_payload),
        config={"configurable": {"thread_id": wf_row.thread_id}},
    )
    final_summary = str(outcome.get("final_summary") or execution_message)
    new_status: Literal["resumed_approved", "resumed_rejected"] = (
        "resumed_approved" if decision == "approved" else "resumed_rejected"
    )
    resumed_at = datetime.now(UTC)
    resource_no = str((wf_row.interrupt_payload_json or {}).get("resource_no") or wf_row.approval_no)

    resolution = ApprovalResolutionSummary(
        approval_id=approval_id,
        approval_no=wf_row.approval_no,
        resource_type=wf_row.resource_type,
        resource_no=resource_no,
        decision=decision,
        approver_name=approver_name,
        decision_comment=decision_comment,
        execution_status=execution_status,
        execution_message=execution_message,
        job_no=job_no,
        thread_id=wf_row.thread_id,
        resumed_at=resumed_at,
    )
    answer = AgentAnswer(
        kind="approval_resumed",
        message=final_summary,
        session_id=wf_row.session_id,
        tool_calls=0,
        approval_resolution=resolution,
        workflow_thread_id=wf_row.thread_id,
        workflow_status=new_status,
    )

    async with session_factory.begin() as write_session:
        locked_wf = await write_session.scalar(
            select(AgentApprovalWorkflow)
            .where(AgentApprovalWorkflow.id == wf_row.id)
            .with_for_update()
        )
        if locked_wf is None or locked_wf.status != "interrupted":
            return None, None

        msg = AgentMessage(
            session_id=locked_wf.session_id,
            role="assistant",
            content=final_summary,
            metadata_json={
                "kind": "approval_resumed",
                "tool_calls": 0,
                "answer": answer.model_dump(mode="json", exclude_none=True),
            },
        )
        write_session.add(msg)
        await write_session.flush()

        locked_wf.status = new_status
        locked_wf.resume_payload_json = resume_payload
        locked_wf.resumed_message_id = msg.id
        locked_wf.resumed_at = resumed_at
        locked_wf.updated_at = resumed_at

        agent_session = await write_session.scalar(
            select(AgentSession).where(AgentSession.id == locked_wf.session_id)
        )
        if agent_session is not None:
            agent_session.updated_at = resumed_at

    return wf_row.session_id, new_status


async def cancel_approval_hitl_workflow(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    approval_id: int,
) -> bool:
    async with session_factory.begin() as session:
        wf_row = await session.scalar(
            select(AgentApprovalWorkflow).where(
                AgentApprovalWorkflow.shop_id == shop_id,
                AgentApprovalWorkflow.approval_id == approval_id,
                AgentApprovalWorkflow.status == "interrupted",
            )
        )
        if wf_row is None:
            return False
        wf_row.status = "cancelled"
        wf_row.updated_at = datetime.now(UTC)
        return True


async def maybe_start_workflow_from_idempotency_key(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    idempotency_key: str | None,
    shop_id: int,
    actor_id: int,
    approval_id: int,
    approval_no: str,
    resource_type: str,
    resource_no: str,
    summary: str,
) -> tuple[str | None, str | None]:
    session_id = parse_agent_session_id_from_idempotency_key(idempotency_key)
    if session_id is None:
        return None, None
    try:
        return await start_approval_hitl_workflow(
            session_factory,
            shop_id=shop_id,
            session_id=session_id,
            approval_id=approval_id,
            approval_no=approval_no,
            resource_type=resource_type,
            resource_no=resource_no,
            summary=summary,
            submitted_by_id=actor_id,
        )
    except Exception:
        logger.warning(
            "Skipped starting HITL workflow from idempotency key for approval_id=%s",
            approval_id,
            exc_info=True,
        )
        return None, None


async def maybe_resume_workflow_from_decision(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    decision: Literal["approved", "rejected"],
    response: ApprovalDecisionResponse,
) -> ApprovalDecisionResponse:
    try:
        resumed_session_id, resumed_status = await resume_approval_hitl_workflow(
            session_factory,
            shop_id=shop_id,
            approval_id=response.approval.id,
            decision=decision,
            approver_name=response.approval.approver_name or "审批员",
            decision_comment=response.approval.decision_comment,
            execution_status=response.execution_status,
            execution_message=response.execution_message,
            job_no=response.job_no,
        )
        if resumed_session_id is not None:
            response.resumed_session_id = resumed_session_id
            response.resumed_workflow_status = resumed_status
    except Exception:
        logger.exception(
            "Failed to resume HITL approval workflow for approval_id=%s",
            response.approval.id,
        )
    return response


async def maybe_cancel_workflow(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    approval_id: int | None,
) -> None:
    if approval_id is None:
        return
    try:
        await cancel_approval_hitl_workflow(
            session_factory,
            shop_id=shop_id,
            approval_id=approval_id,
        )
    except Exception:
        logger.warning(
            "Failed to cancel HITL workflow for approval_id=%s",
            approval_id,
            exc_info=True,
        )


def _build_state_preview(values: Any) -> dict[str, Any]:
    if not isinstance(values, dict):
        return {}
    preview: dict[str, Any] = {}
    for key in (
        "message",
        "task_type",
        "approval_no",
        "resource_type",
        "resource_no",
        "decision",
        "approver_name",
        "execution_status",
        "job_no",
    ):
        val = values.get(key)
        if isinstance(val, (str, int, float, bool)):
            preview[key] = val
    intent = values.get("intent")
    if intent is not None and hasattr(intent, "kind"):
        preview["intent_kind"] = str(intent.kind)
    answer = values.get("answer")
    if answer is not None and hasattr(answer, "kind"):
        preview["answer_kind"] = str(answer.kind)
    return preview


async def _collect_graph_history(
    graph: Any,
    thread_id: str,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    limit: int,
) -> list[CheckpointStepItem]:
    async with session_factory() as read_session:
        rows = list(
            await read_session.scalars(
                select(LangGraphCheckpoint)
                .where(LangGraphCheckpoint.thread_id == thread_id)
                .order_by(LangGraphCheckpoint.id.desc())
                .limit(limit)
            )
        )
    if not rows:
        return []
    created_at_map = {r.checkpoint_id: r.created_at for r in rows}

    snapshots: list[CheckpointStepItem] = []
    async for snap in graph.aget_state_history({"configurable": {"thread_id": thread_id}}):
        cfg = snap.config.get("configurable", {})
        checkpoint_id = str(cfg.get("checkpoint_id") or "")
        parent_cfg = (snap.parent_config or {}).get("configurable", {})
        parent_id = str(parent_cfg["checkpoint_id"]) if parent_cfg.get("checkpoint_id") else None
        meta = snap.metadata if isinstance(snap.metadata, dict) else {}
        step_val = meta.get("step")
        source_val = meta.get("source")
        writes = meta.get("writes")
        if isinstance(writes, dict) and writes:
            writes_keys = [str(k) for k in writes.keys()]
        else:
            seen_names: set[str] = set()
            writes_keys = []
            for task in snap.tasks or ():
                task_name = getattr(task, "name", None)
                if isinstance(task_name, str) and task_name and task_name not in seen_names:
                    seen_names.add(task_name)
                    writes_keys.append(task_name)
        has_interrupt = any(bool(getattr(t, "interrupts", None)) for t in (snap.tasks or ()))
        created_at = created_at_map.get(checkpoint_id) or datetime.now(UTC)
        snapshots.append(
            CheckpointStepItem(
                checkpoint_id=checkpoint_id,
                parent_checkpoint_id=parent_id,
                step=int(step_val) if isinstance(step_val, int) else None,
                source=str(source_val) if source_val is not None else None,
                next_nodes=[str(n) for n in (snap.next or ())],
                writes_keys=writes_keys,
                interrupted=has_interrupt,
                state_preview=_build_state_preview(snap.values),
                created_at=created_at,
            )
        )
        if len(snapshots) >= limit:
            break
    return snapshots


async def list_session_checkpoints(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: int,
    shop_id: int,
    session_id: int,
    limit: int = 30,
) -> AgentSessionCheckpointsResponse:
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

    workflows = list(
        await session.scalars(
            select(AgentApprovalWorkflow)
            .where(AgentApprovalWorkflow.session_id == session_id)
            .order_by(AgentApprovalWorkflow.id.desc())
        )
    )

    checkpointer = PostgresCheckpointSaver(session_factory)
    main_graph = compile_query_graph(checkpointer)
    wf_graph = compile_approval_workflow_graph(checkpointer)
    main_thread_id = build_session_thread_id(shop_id, session_id)

    main_history = await _collect_graph_history(
        main_graph, main_thread_id, session_factory=session_factory, limit=limit
    )

    wf_traces: list[ApprovalWorkflowTrace] = []
    for wf in workflows:
        wf_history = await _collect_graph_history(
            wf_graph, wf.thread_id, session_factory=session_factory, limit=limit
        )
        wf_traces.append(
            ApprovalWorkflowTrace(
                approval_id=wf.approval_id,
                approval_no=wf.approval_no,
                resource_type=wf.resource_type,
                thread_id=wf.thread_id,
                status=wf.status,  # type: ignore[arg-type]
                interrupt_payload=wf.interrupt_payload_json,
                resume_payload=wf.resume_payload_json,
                resumed_message_id=wf.resumed_message_id,
                created_at=wf.created_at,
                resumed_at=wf.resumed_at,
                history=wf_history,
            )
        )

    return AgentSessionCheckpointsResponse(
        session_id=session_id,
        shop_id=shop_id,
        main_thread_id=main_thread_id,
        main_history=main_history,
        approval_workflows=wf_traces,
    )
