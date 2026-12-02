import inspect
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import DEFAULT_SHOP_TIMEZONE, BusinessClock
from app.core.errors import AppError
from app.core.telemetry import get_trace_id
from app.models import (
    AgentTask,
    AgentToolCall,
    Approval,
    Inventory,
    Job,
    OutboxEvent,
    PriceChangeRequest,
    Product,
    Promotion,
    Refund,
    Role,
    Shop,
    Sku,
)
from app.schemas.audit import AgentToolCallTraceItem
from app.schemas.jobs import JobDetail, JobStateDiffItem, JobStatus, JobSummary, JobTab, JobType
from app.services.approval_registry import get_approval_handler
from app.services.audit import list_resource_audit_logs, write_audit_log
from app.services.notifications import create_notification, notify_shop_roles

JOB_TYPE_TO_EVENT_TYPE: dict[str, str] = {
    "promotion_schedule": "promotion.schedule.requested",
    "promotion_activate": "promotion.activate.requested",
    "promotion_complete": "promotion.complete.requested",
    "refund_execute": "refund.execute.requested",
    "price_change_execute": "price_change.execute.requested",
}


class TransientJobError(RuntimeError):
    """表示依赖暂时不可用或网络抖动等可安全退避重试的暂态错误。"""


logger = logging.getLogger(__name__)


FaultInjector = Callable[[Job], Any]


async def next_job_no(session: AsyncSession, shop_id: int, business_day: date) -> str:
    await session.execute(text("SELECT pg_advisory_xact_lock(726300, :shop_id)"), {"shop_id": shop_id})
    prefix = f"JOB-{business_day:%Y%m%d}-"
    existing_count = await session.scalar(
        select(func.count(Job.id)).where(
            Job.shop_id == shop_id,
            Job.job_no.like(f"{prefix}%"),
        )
    )
    return f"{prefix}{(existing_count or 0) + 1:02d}"


def _build_outbox_event(
    *,
    organization_id: int,
    shop_id: int,
    job: Job,
    available_at: datetime | None = None,
    attempt: int | None = None,
) -> OutboxEvent:
    event_type = JOB_TYPE_TO_EVENT_TYPE[job.job_type]
    payload: dict[str, Any] = {
        "job_id": job.id,
        "job_no": job.job_no,
        "job_type": job.job_type,
        "resource_type": job.resource_type,
        "resource_id": job.resource_id,
        "resource_version": job.resource_version,
    }
    if attempt is not None:
        payload["attempt"] = attempt
    if job.trace_id:
        payload["trace_id"] = job.trace_id
    return OutboxEvent(
        event_id=f"evt-{uuid4().hex}",
        organization_id=organization_id,
        shop_id=shop_id,
        event_type=event_type,
        aggregate_type=job.resource_type,
        aggregate_id=job.resource_id,
        payload=payload,
        status="pending",
        available_at=available_at or datetime.now(UTC),
    )


async def enqueue_job_with_outbox(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_id: int,
    job_type: JobType,
    resource_type: str,
    resource_id: int,
    resource_version: int,
    idempotency_key: str,
    payload: dict[str, Any],
    business_day: date,
    max_attempts: int = 3,
    emit_outbox: bool = True,
) -> tuple[Job, bool]:
    existing = await session.scalar(
        select(Job).where(
            Job.organization_id == organization_id,
            Job.job_type == job_type,
            Job.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing, False

    job_no = await next_job_no(session, shop_id, business_day)
    current_trace_id = get_trace_id()
    inserted_id = await session.scalar(
        insert(Job)
        .values(
            organization_id=organization_id,
            shop_id=shop_id,
            job_no=job_no,
            job_type=job_type,
            status="pending",
            resource_type=resource_type,
            resource_id=resource_id,
            resource_version=resource_version,
            idempotency_key=idempotency_key,
            trace_id=current_trace_id,
            payload=payload,
            max_attempts=max_attempts,
        )
        .on_conflict_do_nothing(constraint="uq_jobs_idempotency")
        .returning(Job.id)
    )
    if inserted_id is None:
        concurrent_existing = (
            await session.scalars(
                select(Job).where(
                    Job.organization_id == organization_id,
                    Job.job_type == job_type,
                    Job.idempotency_key == idempotency_key,
                )
            )
        ).one()
        return concurrent_existing, False

    job = (await session.scalars(select(Job).where(Job.id == inserted_id))).one()
    if emit_outbox:
        session.add(_build_outbox_event(organization_id=organization_id, shop_id=shop_id, job=job))
    await session.flush()
    return job, True


async def _run_fault_injector(fault_injector: FaultInjector | None, job: Job) -> None:
    if fault_injector is None:
        return
    outcome = fault_injector(job)
    if inspect.isawaitable(outcome):
        await outcome


async def run_loaded_job(
    session: AsyncSession,
    *,
    job: Job,
    business_now: datetime,
    fault_injector: FaultInjector | None = None,
) -> tuple[str, str]:
    """执行已锁定的 Job（核心消费幂等实现：终态作业直接跳过，绝不重复执行）。"""
    if job.status in ("succeeded", "failed"):
        return job.status, "重复投递已幂等忽略，未重复执行业务状态变更。"

    job.status = "running"
    job.started_at = datetime.now(UTC)
    await session.flush()

    await _run_fault_injector(fault_injector, job)

    handler = get_approval_handler(job.resource_type)
    if handler is None:
        raise AppError(
            400,
            "UNSUPPORTED_JOB_RESOURCE",
            f"暂不支持作业资源类型 {job.resource_type}。",
            detail="Unsupported job resource type",
        )

    outcome = await handler.execute_job(session, job=job, business_now=business_now)
    job.status = outcome.job_status
    job.last_error = None if outcome.job_status == "succeeded" else outcome.message
    job.result_json = {"execution_status": outcome.execution_status, "message": outcome.message}
    job.finished_at = datetime.now(UTC)
    if outcome.notification is not None:
        await create_notification(
            session,
            organization_id=job.organization_id,
            shop_id=job.shop_id,
            user_id=outcome.notification.user_id,
            category=outcome.notification.category,
            title=outcome.notification.title,
            content=outcome.notification.content,
            resource_type=outcome.notification.resource_type,
            resource_id=outcome.notification.resource_id,
        )
    return outcome.execution_status, outcome.message


async def execute_job_in_transaction(
    session: AsyncSession,
    *,
    job_id: int,
    business_now: datetime | None = None,
    clock: BusinessClock | None = None,
    fault_injector: FaultInjector | None = None,
) -> tuple[str, str]:
    job = await session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        raise AppError(404, "JOB_NOT_FOUND", "未找到后台任务。", detail=f"Job {job_id} not found")

    if business_now is not None:
        resolved_now = business_now
    else:
        shop_tz = (
            await session.scalar(select(Shop.timezone).where(Shop.id == job.shop_id))
        ) or DEFAULT_SHOP_TIMEZONE
        resolved_now = await (clock or BusinessClock()).resolve_now(session, shop_tz)

    return await run_loaded_job(
        session,
        job=job,
        business_now=resolved_now,
        fault_injector=fault_injector,
    )


async def record_job_transient_failure(
    session: AsyncSession,
    *,
    job_id: int,
    error_message: str,
    backoff_base_seconds: int = 5,
) -> Literal["retrying", "dead_lettered"]:
    job = await session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        logger.warning("Skipping transient failure recording for missing job_id=%s", job_id)
        return "dead_lettered"
    if job.status in ("succeeded", "failed"):
        return "dead_lettered" if job.status == "failed" else "retrying"
    if job.status == "dead_lettered":
        return "dead_lettered"

    now = datetime.now(UTC)
    previous_attempts = job.attempts
    job.attempts = previous_attempts + 1
    job.last_error = error_message[:2000]

    if job.attempts < job.max_attempts:
        delay_seconds = backoff_base_seconds * (2 ** (job.attempts - 1))
        next_at = now + timedelta(seconds=delay_seconds)
        job.status = "retrying"
        job.available_at = next_at
        session.add(
            _build_outbox_event(
                organization_id=job.organization_id,
                shop_id=job.shop_id,
                job=job,
                available_at=next_at,
                attempt=job.attempts + 1,
            )
        )
        await session.flush()
        return "retrying"

    job.status = "dead_lettered"
    job.finished_at = now
    actor_id = int(job.payload.get("actor_id") or job.payload.get("requester_id") or 1)
    await write_audit_log(
        session,
        organization_id=job.organization_id,
        shop_id=job.shop_id,
        actor_id=actor_id,
        action="job.dead_lettered",
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        before_json={"job_no": job.job_no, "attempts": previous_attempts},
        after_json={
            "job_no": job.job_no,
            "status": "dead_lettered",
            "attempts": job.attempts,
            "last_error": job.last_error,
        },
        metadata_json={"job_id": job.id, "job_no": job.job_no},
    )
    await notify_shop_roles(
        session,
        organization_id=job.organization_id,
        shop_id=job.shop_id,
        roles=(Role.OPERATOR, Role.ADMIN),
        category="job",
        title=f"任务 {job.job_no} 已转入死信队列",
        content=(
            f"连续自动重试 {job.attempts}/{job.max_attempts} 次均失败（{job.last_error}），"
            "请确认系统依赖恢复后在任务中心人工重试。"
        ),
        resource_type="job",
        resource_id=job.id,
    )
    await session.flush()
    return "dead_lettered"


async def record_job_dead_letter(
    session: AsyncSession,
    *,
    job_id: int,
    error_message: str,
    classification: str = "non_retryable",
) -> Literal["dead_lettered", "ignored"]:
    """将不可自动重试异常（如程序异常、业务断言违例）直接记为死信态并通知排查。"""
    job = await session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        logger.warning("Skipping dead-letter recording for missing job_id=%s", job_id)
        return "ignored"
    if job.status in ("succeeded", "failed", "dead_lettered"):
        return "dead_lettered"

    now = datetime.now(UTC)
    previous_attempts = job.attempts
    job.attempts = previous_attempts + 1
    job.last_error = error_message[:2000]
    job.status = "dead_lettered"
    job.finished_at = now
    actor_id = int(job.payload.get("actor_id") or job.payload.get("requester_id") or 1)
    await write_audit_log(
        session,
        organization_id=job.organization_id,
        shop_id=job.shop_id,
        actor_id=actor_id,
        action="job.dead_lettered",
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        before_json={"job_no": job.job_no, "attempts": previous_attempts},
        after_json={
            "job_no": job.job_no,
            "status": "dead_lettered",
            "attempts": job.attempts,
            "last_error": job.last_error,
        },
        metadata_json={"job_id": job.id, "job_no": job.job_no, "classification": classification},
    )
    await notify_shop_roles(
        session,
        organization_id=job.organization_id,
        shop_id=job.shop_id,
        roles=(Role.OPERATOR, Role.ADMIN),
        category="job",
        title=f"任务 {job.job_no} 异常转入死信队列",
        content=(
            f"执行过程触发不可自动重试异常（{job.last_error}），"
            "已移入死信队列等待排查与人工处理。"
        ),
        resource_type="job",
        resource_id=job.id,
    )
    await session.flush()
    return "dead_lettered"


async def retry_dead_letter_job(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_id: int,
    job_id: int,
    actor_id: int,
    business_now: datetime,
) -> JobDetail:
    job = await session.scalar(
        select(Job).where(Job.shop_id == shop_id, Job.id == job_id).with_for_update()
    )
    if job is None:
        raise AppError(404, "JOB_NOT_FOUND", "当前店铺没有找到该任务。", detail="Job not found")
    if job.status == "failed":
        raise AppError(
            409,
            "JOB_BUSINESS_FAILURE_NOT_RETRYABLE",
            "业务复核失败不可直接重试，请核对最新业务状态后重新发起申请。",
            detail="Business validation failure cannot be retried directly",
        )
    if job.status != "dead_lettered":
        raise AppError(
            409,
            "INVALID_JOB_STATE",
            "仅待人工处理（死信）状态的任务支持按原操作重试。",
            detail=f"Cannot retry job in status {job.status}",
        )

    now = datetime.now(UTC)
    before_state = {"status": job.status, "attempts": job.attempts, "last_error": job.last_error}
    job.status = "pending"
    job.attempts = 0
    job.last_error = None
    job.started_at = None
    job.finished_at = None
    job.available_at = now
    job.result_json = None
    active_trace_id = get_trace_id()
    if active_trace_id:
        job.trace_id = active_trace_id
    session.add(_build_outbox_event(organization_id=organization_id, shop_id=shop_id, job=job))

    await write_audit_log(
        session,
        organization_id=organization_id,
        shop_id=shop_id,
        actor_id=actor_id,
        action="job.manual_retry",
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        before_json=before_state,
        after_json={
            "job_no": job.job_no,
            "status": "pending",
            "attempts": 0,
            "retried_at": business_now.isoformat(),
        },
        metadata_json={"job_id": job.id, "job_no": job.job_no},
    )
    await session.flush()
    detail = await get_job_detail(session, shop_id=shop_id, job_id=job.id)
    assert detail is not None
    return detail


def _job_retry_meta(status: str) -> tuple[bool, str | None]:
    if status == "dead_lettered":
        return True, "系统暂时性故障已超出自动重试上限，确认依赖恢复后可按原操作重试，不会重复建单。"
    if status == "failed":
        return (
            False,
            "SKU/价格/时段冲突或退款余额变化属于业务复核失败，不可自动或直接重试，请核对最新状态后重新提交。",
        )
    return False, None


def _resolve_job_stage(job: Job, resource_status: str | None = None) -> str:
    if job.status == "dead_lettered":
        return (job.last_error or "重试超限，等待人工处理")[:40]
    if job.status == "failed":
        return f"业务复核失败（{resource_status or '已拦截'}）"
    if job.status == "retrying":
        return f"自动退避重试中（{job.attempts}/{job.max_attempts}）"
    if job.status == "succeeded":
        if job.job_type == "promotion_schedule":
            return "审批后业务复核通过"
        if job.job_type == "promotion_activate":
            return "到点生效完成"
        if job.job_type == "promotion_complete":
            return "到期结束完成"
        return "执行完成"
    if job.status == "running":
        return "正在执行业务复核"
    return "等待投递执行"


async def _build_job_state_diff(
    session: AsyncSession,
    *,
    shop_id: int,
    job: Job,
    resource_status: str | None,
) -> list[JobStateDiffItem]:
    if job.status != "failed":
        return []
    approval = await session.scalar(
        select(Approval)
        .where(
            Approval.shop_id == shop_id,
            Approval.resource_type == job.resource_type,
            Approval.resource_id == job.resource_id,
            Approval.resource_version == job.resource_version,
        )
        .order_by(Approval.id.desc())
        .limit(1)
    )
    snap = (approval.payload_snapshot or {}) if approval else {}
    diffs: list[JobStateDiffItem] = []

    sku_code = str(snap.get("sku_code") or (job.payload or {}).get("sku_code") or "").upper()
    if sku_code:
        sku_row = (
            await session.execute(
                select(Sku, Product.status, Inventory.available_qty)
                .join(Product, (Product.shop_id == Sku.shop_id) & (Product.id == Sku.product_id))
                .outerjoin(Inventory, Inventory.sku_id == Sku.id)
                .where(Sku.shop_id == shop_id, Sku.sku_code == sku_code)
            )
        ).one_or_none()
        if sku_row is not None:
            sku, prod_status, avail = sku_row
            eff_status = "在售" if (prod_status == "active" and sku.status == "active") else "已下架"
            diffs.append(JobStateDiffItem(label="审批快照 SKU 状态", snapshot_value="在售", actual_value=eff_status))
            snap_price = snap.get("original_price") or snap.get("old_price")
            if snap_price is not None:
                diffs.append(
                    JobStateDiffItem(
                        label="基准售价对照",
                        snapshot_value=f"¥{snap_price}",
                        actual_value=f"¥{sku.current_price:.2f}",
                    )
                )
            if snap.get("available_qty_snapshot") is not None and avail is not None:
                diffs.append(
                    JobStateDiffItem(
                        label="可售库存对照",
                        snapshot_value=f"{snap['available_qty_snapshot']} 件",
                        actual_value=f"{avail} 件",
                    )
                )

    diffs.append(
        JobStateDiffItem(
            label="关联资源状态",
            snapshot_value=f"已批准 V{job.resource_version}",
            actual_value=resource_status or "failed",
        )
    )
    return diffs


def _resolve_job_resource_meta(
    job: Job,
    *,
    promo_no: str | None,
    promo_name: str | None,
    promo_status: str | None,
    refund_no: str | None,
    refund_reason: str | None,
    refund_status: str | None,
    price_no: str | None = None,
    price_reason: str | None = None,
    price_status: str | None = None,
) -> tuple[str, str, str | None]:
    payload = job.payload or {}
    if job.resource_type == "refund":
        order_no = str(payload.get("order_no") or "")
        reason = refund_reason or str(payload.get("reason") or "")
        resource_no = refund_no or str(payload.get("refund_no") or job.resource_id)
        resource_name = f"{order_no} · {reason}" if order_no and reason else (order_no or reason)
        return resource_no, resource_name, refund_status
    if job.resource_type == "price_change":
        sku_code = str(payload.get("sku_code") or "")
        reason = price_reason or str(payload.get("reason") or "")
        resource_no = price_no or str(payload.get("request_no") or job.resource_id)
        resource_name = f"{sku_code} · {reason}" if sku_code and reason else (sku_code or reason)
        return resource_no, resource_name, price_status

    resource_no = promo_no or str(payload.get("promotion_no") or job.resource_id)
    resource_name = promo_name or str(payload.get("promotion_name") or "")
    return resource_no, resource_name, promo_status


async def list_jobs(
    session: AsyncSession,
    *,
    shop_id: int,
    tab: JobTab = "all",
) -> list[JobSummary]:
    query = (
        select(
            Job,
            Promotion.promotion_no,
            Promotion.name,
            Refund.refund_no,
            Refund.reason,
            PriceChangeRequest.request_no,
            PriceChangeRequest.reason,
        )
        .outerjoin(
            Promotion,
            (Promotion.shop_id == Job.shop_id)
            & (Promotion.id == Job.resource_id)
            & (Job.resource_type == "promotion"),
        )
        .outerjoin(
            Refund,
            (Refund.shop_id == Job.shop_id)
            & (Refund.id == Job.resource_id)
            & (Job.resource_type == "refund"),
        )
        .outerjoin(
            PriceChangeRequest,
            (PriceChangeRequest.shop_id == Job.shop_id)
            & (PriceChangeRequest.id == Job.resource_id)
            & (Job.resource_type == "price_change"),
        )
        .where(Job.shop_id == shop_id)
        .order_by(Job.updated_at.desc(), Job.id.desc())
    )
    if tab == "needs_attention":
        query = query.where(Job.status.in_(("failed", "dead_lettered", "retrying")))
    elif tab == "completed":
        query = query.where(Job.status == "succeeded")

    rows = (await session.execute(query)).all()
    summaries: list[JobSummary] = []
    for job, promo_no, promo_name, refund_no, refund_reason, price_no, price_reason in rows:
        resource_no, resource_name, _ = _resolve_job_resource_meta(
            job,
            promo_no=promo_no,
            promo_name=promo_name,
            promo_status=None,
            refund_no=refund_no,
            refund_reason=refund_reason,
            refund_status=None,
            price_no=price_no,
            price_reason=price_reason,
            price_status=None,
        )
        summaries.append(
            JobSummary(
                id=job.id,
                job_no=job.job_no,
                job_type=cast(JobType, job.job_type),
                status=cast(JobStatus, job.status),
                current_stage=_resolve_job_stage(job),
                resource_type=job.resource_type,
                resource_id=job.resource_id,
                resource_no=resource_no,
                resource_name=resource_name,
                resource_version=job.resource_version,
                attempts=job.attempts,
                max_attempts=job.max_attempts,
                available_at=job.available_at,
                last_error=job.last_error,
                started_at=job.started_at,
                finished_at=job.finished_at,
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
        )
    return summaries


async def get_job_detail(
    session: AsyncSession,
    *,
    shop_id: int,
    job_id: int,
) -> JobDetail | None:
    row = (
        await session.execute(
            select(
                Job,
                Promotion.promotion_no,
                Promotion.name,
                Promotion.status,
                Refund.refund_no,
                Refund.reason,
                Refund.status,
                PriceChangeRequest.request_no,
                PriceChangeRequest.reason,
                PriceChangeRequest.status,
            )
            .outerjoin(
                Promotion,
                (Promotion.shop_id == Job.shop_id)
                & (Promotion.id == Job.resource_id)
                & (Job.resource_type == "promotion"),
            )
            .outerjoin(
                Refund,
                (Refund.shop_id == Job.shop_id)
                & (Refund.id == Job.resource_id)
                & (Job.resource_type == "refund"),
            )
            .outerjoin(
                PriceChangeRequest,
                (PriceChangeRequest.shop_id == Job.shop_id)
                & (PriceChangeRequest.id == Job.resource_id)
                & (Job.resource_type == "price_change"),
            )
            .where(Job.shop_id == shop_id, Job.id == job_id)
        )
    ).one_or_none()
    if row is None:
        return None
    (
        job,
        promo_no,
        promo_name,
        promo_status,
        refund_no,
        refund_reason,
        refund_status,
        price_no,
        price_reason,
        price_status,
    ) = row
    resource_no, resource_name, resource_status = _resolve_job_resource_meta(
        job,
        promo_no=promo_no,
        promo_name=promo_name,
        promo_status=promo_status,
        refund_no=refund_no,
        refund_reason=refund_reason,
        refund_status=refund_status,
        price_no=price_no,
        price_reason=price_reason,
        price_status=price_status,
    )
    audit_logs = await list_resource_audit_logs(
        session,
        shop_id=shop_id,
        resource_type=job.resource_type,
        resource_id=job.resource_id,
    )
    job_note_logs = await list_resource_audit_logs(
        session,
        shop_id=shop_id,
        resource_type="job",
        resource_id=job.id,
    )
    manual_notes = [entry for entry in job_note_logs if entry.action == "job.manual_note"]

    tool_calls: list[AgentToolCallTraceItem] = []
    if job.trace_id:
        tc_rows = (
            await session.scalars(
                select(AgentToolCall)
                .join(AgentTask, AgentTask.id == AgentToolCall.task_id)
                .where(AgentTask.trace_id == job.trace_id)
                .order_by(AgentToolCall.id.asc())
            )
        ).all()
        tool_calls = [
            AgentToolCallTraceItem(
                id=tc.id,
                tool_name=tc.tool_name,
                status=tc.status,
                duration_ms=tc.duration_ms,
                error=tc.error,
                response_summary=tc.response_summary,
                created_at=tc.created_at,
            )
            for tc in tc_rows
        ]

    state_diff = await _build_job_state_diff(
        session,
        shop_id=shop_id,
        job=job,
        resource_status=resource_status,
    )
    can_retry, retry_hint = _job_retry_meta(job.status)
    return JobDetail(
        id=job.id,
        job_no=job.job_no,
        job_type=cast(JobType, job.job_type),
        status=cast(JobStatus, job.status),
        current_stage=_resolve_job_stage(job, resource_status),
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        resource_no=resource_no,
        resource_name=resource_name,
        resource_version=job.resource_version,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        available_at=job.available_at,
        last_error=job.last_error,
        started_at=job.started_at,
        finished_at=job.finished_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        idempotency_key=job.idempotency_key,
        trace_id=job.trace_id,
        payload=job.payload or {},
        result_json=job.result_json,
        resource_status=resource_status,
        can_retry=can_retry,
        retry_hint=retry_hint,
        audit_logs=audit_logs,
        tool_calls=tool_calls,
        state_diff=state_diff,
        manual_notes=manual_notes,
    )


async def add_job_manual_note(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_id: int,
    job_id: int,
    actor_id: int,
    note: str,
) -> JobDetail:
    job = await session.scalar(
        select(Job).where(Job.shop_id == shop_id, Job.id == job_id).with_for_update()
    )
    if job is None:
        raise AppError(404, "JOB_NOT_FOUND", "当前店铺没有找到该任务。", detail="Job not found")
    await write_audit_log(
        session,
        organization_id=organization_id,
        shop_id=shop_id,
        actor_id=actor_id,
        action="job.manual_note",
        resource_type="job",
        resource_id=job.id,
        before_json=None,
        after_json={"job_no": job.job_no, "note": note},
        metadata_json={"resource_type": job.resource_type, "resource_id": job.resource_id},
    )
    await session.flush()
    detail = await get_job_detail(session, shop_id=shop_id, job_id=job.id)
    assert detail is not None
    return detail
