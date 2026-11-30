from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import DEFAULT_SHOP_TIMEZONE
from app.core.telemetry import get_trace_id
from app.models.agent import AgentSession, AgentTask, AgentToolCall
from app.models.org import Shop, User
from app.models.reliability import AuditLog
from app.schemas.audit import (
    AgentTaskTraceItem,
    AgentToolCallTraceItem,
    AgentTraceListResponse,
    AuditListResponse,
    AuditRecordItem,
)
from app.schemas.promotions import AuditLogEntry


async def write_audit_log(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_id: int,
    actor_id: int,
    action: str,
    resource_type: str,
    resource_id: int,
    before_json: dict[str, Any] | None = None,
    after_json: dict[str, Any] | None = None,
    metadata_json: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        organization_id=organization_id,
        shop_id=shop_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        trace_id=trace_id or get_trace_id(),
        before_json=before_json,
        after_json=after_json,
        metadata_json=metadata_json,
    )
    session.add(entry)
    await session.flush()
    return entry


async def list_resource_audit_logs(
    session: AsyncSession,
    *,
    shop_id: int,
    resource_type: str,
    resource_id: int,
) -> list[AuditLogEntry]:
    query = (
        select(
            AuditLog.id,
            AuditLog.action,
            AuditLog.actor_id,
            User.name.label("actor_name"),
            AuditLog.before_json,
            AuditLog.after_json,
            AuditLog.metadata_json,
            AuditLog.created_at,
        )
        .join(User, User.id == AuditLog.actor_id)
        .where(
            AuditLog.shop_id == shop_id,
            AuditLog.resource_type == resource_type,
            AuditLog.resource_id == resource_id,
        )
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    )
    return [AuditLogEntry.model_validate(row) for row in (await session.execute(query)).mappings()]


async def list_shop_audit_logs(
    session: AsyncSession,
    *,
    shop_id: int,
    action: str | None = None,
    keyword: str | None = None,
    trace_id: str | None = None,
    business_date: date | None = None,
    limit: int = 50,
) -> AuditListResponse:
    shop_row = (
        await session.execute(select(Shop.name, Shop.timezone).where(Shop.id == shop_id))
    ).one_or_none()
    shop_name = shop_row[0] if shop_row else f"店铺 #{shop_id}"
    tz_name = shop_row[1] if shop_row else DEFAULT_SHOP_TIMEZONE

    stmt = (
        select(AuditLog, User.name)
        .join(User, User.id == AuditLog.actor_id)
        .where(AuditLog.shop_id == shop_id)
    )
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
    if trace_id:
        stmt = stmt.where(AuditLog.trace_id == trace_id.strip())
    if business_date is not None:
        tz = ZoneInfo(tz_name)
        day_start = datetime.combine(business_date, time.min, tz)
        day_end = day_start + timedelta(days=1)
        stmt = stmt.where(AuditLog.created_at >= day_start, AuditLog.created_at < day_end)
    if keyword:
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                User.name.ilike(kw),
                AuditLog.action.ilike(kw),
                AuditLog.resource_type.ilike(kw),
                AuditLog.trace_id.ilike(kw),
            )
        )

    total = (
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    ) or 0

    rows = (
        await session.execute(
            stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(max(1, min(200, limit)))
        )
    ).all()

    items = [
        AuditRecordItem(
            id=audit.id,
            action=audit.action,
            resource_type=audit.resource_type,
            resource_id=audit.resource_id,
            actor_id=audit.actor_id,
            actor_name=actor_name,
            shop_id=audit.shop_id,
            shop_name=shop_name,
            trace_id=audit.trace_id,
            before_json=audit.before_json,
            after_json=audit.after_json,
            metadata_json=audit.metadata_json,
            created_at=audit.created_at,
        )
        for audit, actor_name in rows
    ]
    return AuditListResponse(items=items, total=total)


async def list_shop_agent_traces(
    session: AsyncSession,
    *,
    shop_id: int,
    task_type: str | None = None,
    status: str | None = None,
    trace_id: str | None = None,
    keyword: str | None = None,
    limit: int = 40,
) -> AgentTraceListResponse:
    stmt = (
        select(AgentTask, AgentSession, User.name)
        .join(AgentSession, AgentSession.id == AgentTask.session_id)
        .join(User, User.id == AgentSession.user_id)
        .where(AgentSession.shop_id == shop_id)
    )
    if task_type:
        stmt = stmt.where(AgentTask.task_type == task_type.strip())
    if status:
        stmt = stmt.where(AgentTask.status == status.strip())
    if trace_id:
        stmt = stmt.where(AgentTask.trace_id == trace_id.strip())
    if keyword:
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                User.name.ilike(kw),
                AgentTask.task_type.ilike(kw),
                AgentTask.trace_id.ilike(kw),
                AgentTask.model_name.ilike(kw),
            )
        )

    total = (
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    ) or 0

    rows = (
        await session.execute(
            stmt.order_by(AgentTask.created_at.desc(), AgentTask.id.desc()).limit(max(1, min(100, limit)))
        )
    ).all()

    task_ids = [task.id for task, _sess, _uname in rows]
    calls_by_task: dict[int, list[AgentToolCallTraceItem]] = {tid: [] for tid in task_ids}
    if task_ids:
        call_rows = (
            await session.scalars(
                select(AgentToolCall)
                .where(AgentToolCall.task_id.in_(task_ids))
                .order_by(AgentToolCall.id.asc())
            )
        ).all()
        for call in call_rows:
            calls_by_task.setdefault(call.task_id, []).append(
                AgentToolCallTraceItem(
                    id=call.id,
                    tool_name=call.tool_name,
                    status=call.status,
                    duration_ms=call.duration_ms,
                    error=call.error,
                    response_summary=call.response_summary,
                    created_at=call.created_at,
                )
            )

    items: list[AgentTaskTraceItem] = []
    for task, sess, actor_name in rows:
        task_calls = calls_by_task.get(task.id, [])
        raw_msg = str((task.input_json or {}).get("message") or "")
        clipped_msg = raw_msg[:120] + ("…" if len(raw_msg) > 120 else "")
        items.append(
            AgentTaskTraceItem(
                task_id=task.id,
                session_id=sess.id,
                task_no=f"T-{task.id}",
                task_type=task.task_type,
                status=task.status,
                actor_id=sess.user_id,
                actor_name=actor_name,
                llm_provider=task.llm_provider,
                model_name=task.model_name,
                trace_id=task.trace_id,
                user_message=clipped_msg,
                total_duration_ms=sum(c.duration_ms or 0 for c in task_calls),
                tool_calls=task_calls,
                created_at=task.created_at,
            )
        )
    return AgentTraceListResponse(items=items, total=total)
