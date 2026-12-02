import json
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import DEFAULT_SHOP_TIMEZONE
from app.core.errors import AppError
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
    FlatCallDetailResponse,
    FlatCallImpactStep,
    FlatCallListResponse,
    FlatCallRecordItem,
)
from app.schemas.promotions import AuditLogEntry

TOOL_PURPOSE_MAP: dict[str, str] = {
    "query_sales": "销量查询",
    "query_catalog": "商品与 SKU 详情",
    "query_order": "订单与退款资格核查",
    "search_knowledge": "知识库规则检索",
    "get_analytics_overview": "经营指标聚合查询",
    "get_daily_report": "经营日报查询",
    "get_inventory_turnover": "库存周转查询",
    "get_catalog_health": "商品资料与补货巡检",
    "list_promotions": "活动冲突检查",
    "get_promotion_review": "活动效果复盘",
}

TASK_MODEL_PURPOSE_MAP: dict[str, str] = {
    "sales_query": "识别销量查询意图与口径归纳",
    "knowledge_qa": "知识库语义问答归纳",
    "promotion_preview": "识别促销意图与方案生成",
    "promotion_clarify": "追问补全促销参数",
    "promotion_submit": "确认促销方案提交意图",
    "price_change_preview": "识别调价意图与方案生成",
    "refund_preview": "识别退款意图与方案生成",
    "analytics_research": "多 Agent 协同规划与事实归纳",
}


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


def _format_tool_target(request_json: dict[str, Any] | None, shop_name: str) -> str:
    req = request_json or {}
    sku = req.get("sku_code") or req.get("sku")
    order_no = req.get("order_no")
    query_txt = req.get("query")
    if sku:
        return f"{shop_name} · {str(sku).upper()}"
    if order_no:
        return f"{shop_name} · {order_no}"
    if query_txt:
        return f"{shop_name} · {str(query_txt)[:36]}"
    return shop_name


async def list_shop_flat_calls(
    session: AsyncSession,
    *,
    shop_id: int,
    call_type: Literal["model", "tool"] | None = None,
    status: str | None = None,
    trace_id: str | None = None,
    keyword: str | None = None,
    limit: int = 80,
) -> FlatCallListResponse:
    shop_name = (await session.scalar(select(Shop.name).where(Shop.id == shop_id))) or f"店铺 #{shop_id}"
    stmt = (
        select(AgentTask, AgentSession, User.name)
        .join(AgentSession, AgentSession.id == AgentTask.session_id)
        .join(User, User.id == AgentSession.user_id)
        .where(AgentSession.shop_id == shop_id)
        .order_by(AgentTask.created_at.desc(), AgentTask.id.desc())
        .limit(100)
    )
    if trace_id:
        stmt = stmt.where(AgentTask.trace_id == trace_id.strip())
    task_rows = (await session.execute(stmt)).all()
    task_ids = [t.id for t, _s, _u in task_rows]
    calls_by_task: dict[int, list[AgentToolCall]] = {tid: [] for tid in task_ids}
    if task_ids:
        for call in (
            await session.scalars(
                select(AgentToolCall)
                .where(AgentToolCall.task_id.in_(task_ids))
                .order_by(AgentToolCall.created_at.desc(), AgentToolCall.id.desc())
            )
        ).all():
            calls_by_task.setdefault(call.task_id, []).append(call)

    flat_items: list[FlatCallRecordItem] = []
    for task, _sess, _uname in task_rows:
        task_no = f"T-{task.id}"
        for call in calls_by_task.get(task.id, []):
            summary_txt = call.error or json.dumps(call.response_summary or {}, ensure_ascii=False)
            flat_items.append(
                FlatCallRecordItem(
                    call_id=f"tool-{call.id}",
                    task_id=task.id,
                    task_no=task_no,
                    call_type="tool",
                    purpose=TOOL_PURPOSE_MAP.get(call.tool_name, call.tool_name),
                    target=_format_tool_target(call.request_json, shop_name),
                    status=call.status,
                    duration_ms=call.duration_ms or 0,
                    error=call.error,
                    summary=summary_txt[:180],
                    trace_id=task.trace_id,
                    created_at=call.created_at,
                )
            )
        if task.llm_provider or task.model_name:
            raw_msg = str((task.input_json or {}).get("message") or "")
            model_status = "failed" if task.status == "unsupported" else "succeeded"
            flat_items.append(
                FlatCallRecordItem(
                    call_id=f"model-{task.id}",
                    task_id=task.id,
                    task_no=task_no,
                    call_type="model",
                    purpose=TASK_MODEL_PURPOSE_MAP.get(task.task_type, task.task_type),
                    target=f"{task.llm_provider or 'gateway'} / {task.model_name or 'default'}",
                    status=model_status,
                    duration_ms=sum(c.duration_ms or 0 for c in calls_by_task.get(task.id, [])),
                    error=None,
                    summary=raw_msg[:120] or task.task_type,
                    trace_id=task.trace_id,
                    created_at=task.created_at,
                )
            )

    filtered: list[FlatCallRecordItem] = []
    kw = keyword.strip().lower() if keyword and keyword.strip() else None
    for item in sorted(flat_items, key=lambda x: x.created_at, reverse=True):
        if call_type and item.call_type != call_type:
            continue
        if status and item.status != status:
            continue
        if kw and not (
            kw in item.task_no.lower()
            or kw in item.purpose.lower()
            or kw in item.target.lower()
            or kw in item.summary.lower()
            or (item.trace_id and kw in item.trace_id.lower())
        ):
            continue
        filtered.append(item)

    return FlatCallListResponse(items=filtered[:limit], total=len(filtered))


async def get_shop_flat_call_detail(
    session: AsyncSession,
    *,
    shop_id: int,
    call_id: str,
) -> FlatCallDetailResponse:
    shop_name = (await session.scalar(select(Shop.name).where(Shop.id == shop_id))) or f"店铺 #{shop_id}"
    if call_id.startswith("tool-") and call_id[5:].isdigit():
        raw_id = int(call_id[5:])
        row = (
            await session.execute(
                select(AgentToolCall, AgentTask, AgentSession, User.name)
                .join(AgentTask, AgentTask.id == AgentToolCall.task_id)
                .join(AgentSession, AgentSession.id == AgentTask.session_id)
                .join(User, User.id == AgentSession.user_id)
                .where(AgentSession.shop_id == shop_id, AgentToolCall.id == raw_id)
            )
        ).one_or_none()
        if row is None:
            raise AppError(404, "CALL_NOT_FOUND", "当前店铺没有找到该调用记录。", detail="Call not found")
        call, task, _sess, actor_name = row
        summary_txt = call.error or json.dumps(call.response_summary or {}, ensure_ascii=False)
        impact_steps = [
            FlatCallImpactStep(
                title="确认查询对象",
                detail=_format_tool_target(call.request_json, shop_name),
                status="done",
            ),
            FlatCallImpactStep(
                title=f"调用工具 {call.tool_name}",
                detail=call.error or "工具返回真实数据库快照",
                status="failed" if call.status == "failed" else "done",
            ),
            FlatCallImpactStep(
                title="后续业务方案护栏",
                detail=(
                    "已停止依赖该结果的方案生成与审批提交，未写入任何业务表"
                    if call.status == "failed"
                    else "工具结果已写入当前会话事实栏"
                ),
                status="blocked" if call.status == "failed" else "done",
            ),
        ]
        advice = (
            "请排查对应业务依赖或沙箱故障注入规则，恢复后在 Agent 对话重新发起查询；切勿使用过期缓存数据代替实时结果。"
            if call.status == "failed"
            else "本次工具调用正常完成，仅记录用于排障与审计追溯。"
        )
        return FlatCallDetailResponse(
            call_id=call_id,
            task_id=task.id,
            task_no=f"T-{task.id}",
            call_type="tool",
            purpose=TOOL_PURPOSE_MAP.get(call.tool_name, call.tool_name),
            target=_format_tool_target(call.request_json, shop_name),
            status=call.status,
            duration_ms=call.duration_ms or 0,
            error=call.error,
            summary=summary_txt,
            trace_id=task.trace_id,
            created_at=call.created_at,
            shop_name=shop_name,
            actor_name=actor_name,
            task_type=task.task_type,
            task_status=task.status,
            user_message=str((task.input_json or {}).get("message") or ""),
            llm_provider=task.llm_provider,
            model_name=task.model_name,
            impact_steps=impact_steps,
            advice=advice,
        )

    if call_id.startswith("model-") and call_id[6:].isdigit():
        raw_task_id = int(call_id[6:])
        model_row = (
            await session.execute(
                select(AgentTask, AgentSession, User.name)
                .join(AgentSession, AgentSession.id == AgentTask.session_id)
                .join(User, User.id == AgentSession.user_id)
                .where(AgentSession.shop_id == shop_id, AgentTask.id == raw_task_id)
            )
        ).one_or_none()
        if model_row is None:
            raise AppError(404, "CALL_NOT_FOUND", "当前店铺没有找到该调用记录。", detail="Call not found")
        task, _sess, actor_name = model_row
        failed = task.status == "unsupported"
        return FlatCallDetailResponse(
            call_id=call_id,
            task_id=task.id,
            task_no=f"T-{task.id}",
            call_type="model",
            purpose=TASK_MODEL_PURPOSE_MAP.get(task.task_type, task.task_type),
            target=f"{task.llm_provider or 'gateway'} / {task.model_name or 'default'}",
            status="failed" if failed else "succeeded",
            duration_ms=0,
            error="当前请求不在受支持能力边界内" if failed else None,
            summary=str((task.input_json or {}).get("message") or task.task_type),
            trace_id=task.trace_id,
            created_at=task.created_at,
            shop_name=shop_name,
            actor_name=actor_name,
            task_type=task.task_type,
            task_status=task.status,
            user_message=str((task.input_json or {}).get("message") or ""),
            llm_provider=task.llm_provider,
            model_name=task.model_name,
            impact_steps=[
                FlatCallImpactStep(title="接收用户提问", detail=shop_name, status="done"),
                FlatCallImpactStep(
                    title="模型意图与回答生成",
                    detail=f"{task.llm_provider or 'gateway'} / {task.model_name or 'default'}",
                    status="failed" if failed else "done",
                ),
            ],
            advice="模型渠道由后端 .env 托管，前端仅展示调用摘要与边界提示。",
        )

    raise AppError(404, "CALL_NOT_FOUND", "无效的调用记录编号。", detail="Invalid call_id")
