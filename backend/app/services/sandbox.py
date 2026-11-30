from datetime import date, timedelta
from typing import cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import DEFAULT_SHOP_TIMEZONE, BusinessClock
from app.core.config import DEFAULT_SANDBOX_BUSINESS_DATE, AppSettings
from app.core.errors import AppError
from app.models import (
    Approval,
    AuditLog,
    Job,
    KnowledgeDocument,
    Order,
    Promotion,
    SandboxFaultRule,
    SandboxRuntimeState,
    Shop,
    Sku,
    User,
)
from app.schemas.auth import OrgAdminContext
from app.schemas.sandbox import (
    FaultScenario,
    SandboxClockUpdateRequest,
    SandboxFaultCreateRequest,
    SandboxFaultRuleItem,
    SandboxOperationLogItem,
    SandboxSampleStats,
    SandboxSeedResponse,
    SandboxStatusResponse,
)
from app.services.audit import write_audit_log

SANDBOX_SCENARIO_LABELS: dict[str, str] = {
    "worker_transient_error": "Worker 暂态故障（自动重试→DLQ）",
    "worker_non_retryable_error": "Worker 不可恢复异常（直入 DLQ）",
    "rerank_timeout": "知识库 Rerank 超时降级",
}


def _to_fault_item(rule: SandboxFaultRule) -> SandboxFaultRuleItem:
    return SandboxFaultRuleItem(
        id=rule.id,
        shop_id=rule.shop_id,
        scenario=cast(FaultScenario, rule.scenario),
        target_job_no=rule.target_job_no,
        target_resource_type=rule.target_resource_type,
        remaining_hits=rule.remaining_hits,
        enabled=rule.enabled,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def _format_audit_summary(entry: AuditLog) -> str:
    after = entry.after_json or {}
    if entry.action == "sandbox.clock.updated":
        return f"业务日期调整为 {after.get('business_date') or '基准日'}"
    if entry.action == "sandbox.seed":
        return "执行沙箱基础与演示数据幂等初始化"
    if entry.action == "sandbox.fault.created":
        label = SANDBOX_SCENARIO_LABELS.get(str(after.get("scenario") or ""), str(after.get("scenario") or ""))
        target = after.get("target_job_no") or after.get("target_resource_type") or "全范围"
        return f"注入故障：{label}（目标：{target}，次数：{after.get('remaining_hits')}）"
    if entry.action == "sandbox.fault.disabled":
        return f"停用故障规则 #{entry.resource_id}"
    if entry.action == "sandbox.fault.triggered":
        label = SANDBOX_SCENARIO_LABELS.get(str(after.get("scenario") or ""), str(after.get("scenario") or ""))
        return f"已触发故障：{label}"
    return entry.action


async def get_sandbox_status(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    settings: AppSettings,
    clock: BusinessClock,
) -> SandboxStatusResponse:
    shop_ids_subq = select(Shop.id).where(Shop.organization_id == org_admin.organization_id)
    default_tz = (
        await session.scalar(
            select(Shop.timezone).where(Shop.id == org_admin.default_shop_id)
        )
    ) or DEFAULT_SHOP_TIMEZONE
    resolved_date = await clock.resolve_business_date(session, default_tz)

    stats = SandboxSampleStats(
        shops=(
            await session.scalar(
                select(func.count(Shop.id)).where(Shop.organization_id == org_admin.organization_id)
            )
        )
        or 0,
        skus=(await session.scalar(select(func.count(Sku.id)).where(Sku.shop_id.in_(shop_ids_subq)))) or 0,
        orders=(await session.scalar(select(func.count(Order.id)).where(Order.shop_id.in_(shop_ids_subq)))) or 0,
        promotions=(
            await session.scalar(select(func.count(Promotion.id)).where(Promotion.shop_id.in_(shop_ids_subq)))
        )
        or 0,
        approvals=(
            await session.scalar(
                select(func.count(Approval.id)).where(Approval.organization_id == org_admin.organization_id)
            )
        )
        or 0,
        jobs=(
            await session.scalar(select(func.count(Job.id)).where(Job.organization_id == org_admin.organization_id))
        )
        or 0,
        knowledge_docs=(
            await session.scalar(
                select(func.count(KnowledgeDocument.id)).where(
                    KnowledgeDocument.organization_id == org_admin.organization_id
                )
            )
        )
        or 0,
    )

    rules = (
        await session.scalars(
            select(SandboxFaultRule)
            .where(SandboxFaultRule.organization_id == org_admin.organization_id)
            .order_by(SandboxFaultRule.enabled.desc(), SandboxFaultRule.id.desc())
        )
    ).all()

    recent_rows = (
        await session.execute(
            select(AuditLog, User.name)
            .join(User, User.id == AuditLog.actor_id)
            .where(
                AuditLog.organization_id == org_admin.organization_id,
                AuditLog.action.like("sandbox.%"),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(15)
        )
    ).all()

    recent_operations = [
        SandboxOperationLogItem(
            id=audit.id,
            action=audit.action,
            actor_name=actor_name,
            summary=_format_audit_summary(audit),
            trace_id=audit.trace_id,
            created_at=audit.created_at,
        )
        for audit, actor_name in recent_rows
    ]

    return SandboxStatusResponse(
        sandbox_mode=settings.sandbox_mode,
        environment_label="本地业务沙箱" if settings.sandbox_mode else "非沙箱环境",
        business_date=resolved_date,
        default_business_date=settings.sandbox_business_date or DEFAULT_SANDBOX_BUSINESS_DATE,
        timezone=default_tz,
        stats=stats,
        fault_rules=[_to_fault_item(rule) for rule in rules],
        recent_operations=recent_operations,
    )


async def update_sandbox_clock(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    payload: SandboxClockUpdateRequest,
    settings: AppSettings,
    clock: BusinessClock,
) -> SandboxStatusResponse:
    runtime_state = await session.scalar(
        select(SandboxRuntimeState)
        .where(SandboxRuntimeState.env_key == "default")
        .with_for_update()
    )
    current_date = await clock.resolve_business_date(session)
    if payload.action == "reset":
        next_date: date | None = None
    elif payload.action == "set":
        if payload.business_date is None:
            raise AppError(422, "BUSINESS_DATE_REQUIRED", "请指定目标业务日期。", detail="business_date required")
        next_date = payload.business_date
    else:
        days = payload.advance_days or 1
        next_date = current_date + timedelta(days=days)

    if runtime_state is None:
        runtime_state = SandboxRuntimeState(
            env_key="default",
            business_date=next_date,
            updated_by=org_admin.user_id,
        )
        session.add(runtime_state)
        await session.flush()
    else:
        runtime_state.business_date = next_date
        runtime_state.updated_by = org_admin.user_id

    effective_date = next_date or (settings.sandbox_business_date or DEFAULT_SANDBOX_BUSINESS_DATE)
    await write_audit_log(
        session,
        organization_id=org_admin.organization_id,
        shop_id=org_admin.default_shop_id,
        actor_id=org_admin.user_id,
        action="sandbox.clock.updated",
        resource_type="sandbox_clock",
        resource_id=runtime_state.id,
        before_json={"business_date": current_date.isoformat()},
        after_json={"business_date": effective_date.isoformat(), "action": payload.action},
        metadata_json={"scope": "organization"},
    )
    await session.flush()
    return await get_sandbox_status(session, org_admin=org_admin, settings=settings, clock=clock)


async def create_fault_rule(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    payload: SandboxFaultCreateRequest,
) -> SandboxFaultRuleItem:
    if payload.shop_id is not None:
        owned_shop = await session.scalar(
            select(Shop.id).where(
                Shop.id == payload.shop_id,
                Shop.organization_id == org_admin.organization_id,
            )
        )
        if owned_shop is None:
            raise AppError(404, "SHOP_NOT_FOUND", "目标店铺不存在或不属于当前组织。", detail="Shop not found")

    cleaned_job_no = payload.target_job_no.strip().upper() if payload.target_job_no else None
    cleaned_res_type = payload.target_resource_type.strip().lower() if payload.target_resource_type else None
    rule = SandboxFaultRule(
        organization_id=org_admin.organization_id,
        shop_id=payload.shop_id,
        scenario=payload.scenario,
        target_job_no=cleaned_job_no or None,
        target_resource_type=cleaned_res_type or None,
        remaining_hits=payload.remaining_hits,
        enabled=True,
        created_by=org_admin.user_id,
    )
    session.add(rule)
    await session.flush()

    await write_audit_log(
        session,
        organization_id=org_admin.organization_id,
        shop_id=payload.shop_id or org_admin.default_shop_id,
        actor_id=org_admin.user_id,
        action="sandbox.fault.created",
        resource_type="sandbox_fault_rule",
        resource_id=rule.id,
        after_json={
            "scenario": rule.scenario,
            "target_job_no": rule.target_job_no,
            "target_resource_type": rule.target_resource_type,
            "remaining_hits": rule.remaining_hits,
        },
        metadata_json={"scope": "organization"},
    )
    await session.flush()
    return _to_fault_item(rule)


async def disable_fault_rule(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    rule_id: int,
) -> SandboxFaultRuleItem:
    rule = await session.scalar(
        select(SandboxFaultRule)
        .where(
            SandboxFaultRule.id == rule_id,
            SandboxFaultRule.organization_id == org_admin.organization_id,
        )
        .with_for_update()
    )
    if rule is None:
        raise AppError(404, "FAULT_RULE_NOT_FOUND", "未找到指定的故障注入规则。", detail="Fault rule not found")

    prev_enabled = rule.enabled
    rule.enabled = False
    await write_audit_log(
        session,
        organization_id=org_admin.organization_id,
        shop_id=rule.shop_id or org_admin.default_shop_id,
        actor_id=org_admin.user_id,
        action="sandbox.fault.disabled",
        resource_type="sandbox_fault_rule",
        resource_id=rule.id,
        before_json={"enabled": prev_enabled},
        after_json={"enabled": False, "scenario": rule.scenario},
        metadata_json={"scope": "organization"},
    )
    await session.flush()
    return _to_fault_item(rule)


async def consume_worker_fault_rule(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: int,
) -> str | None:
    """
    在独立短事务中原子匹配并扣减持久化 Worker 故障注入规则，避免业务事务回滚导致命中次数无法递减。
    """
    async with session_factory.begin() as session:
        if not hasattr(session, "scalar"):
            return None
        job = await session.scalar(select(Job).where(Job.id == job_id))
        if job is None or job.status in ("succeeded", "failed", "dead_lettered"):
            return None
        rule = await session.scalar(
            select(SandboxFaultRule)
            .where(
                SandboxFaultRule.organization_id == job.organization_id,
                SandboxFaultRule.enabled.is_(True),
                SandboxFaultRule.scenario.in_(("worker_transient_error", "worker_non_retryable_error")),
                or_(SandboxFaultRule.shop_id.is_(None), SandboxFaultRule.shop_id == job.shop_id),
                or_(SandboxFaultRule.target_job_no.is_(None), SandboxFaultRule.target_job_no == job.job_no),
                or_(
                    SandboxFaultRule.target_resource_type.is_(None),
                    SandboxFaultRule.target_resource_type == job.resource_type,
                ),
            )
            .order_by(SandboxFaultRule.id.asc())
            .with_for_update()
        )
        if rule is None:
            return None

        if rule.remaining_hits == 0:
            rule.enabled = False
            return None

        scenario = rule.scenario
        if rule.remaining_hits > 0:
            rule.remaining_hits -= 1
            if rule.remaining_hits == 0:
                rule.enabled = False

        actor_id = rule.created_by or int((job.payload or {}).get("actor_id") or 1)
        await write_audit_log(
            session,
            organization_id=job.organization_id,
            shop_id=job.shop_id,
            actor_id=actor_id,
            action="sandbox.fault.triggered",
            resource_type="sandbox_fault_rule",
            resource_id=rule.id,
            after_json={
                "scenario": scenario,
                "job_no": job.job_no,
                "remaining_hits": rule.remaining_hits,
            },
            metadata_json={"job_id": job.id},
        )
        return scenario


async def consume_rerank_fault_rule(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    organization_id: int,
    shop_id: int,
) -> bool:
    """在独立短事务中检查并扣减知识库 Rerank 超时降级注入规则。"""
    async with session_factory.begin() as session:
        rule = await session.scalar(
            select(SandboxFaultRule)
            .where(
                SandboxFaultRule.organization_id == organization_id,
                SandboxFaultRule.enabled.is_(True),
                SandboxFaultRule.scenario == "rerank_timeout",
                or_(SandboxFaultRule.shop_id.is_(None), SandboxFaultRule.shop_id == shop_id),
            )
            .order_by(SandboxFaultRule.id.asc())
            .with_for_update()
        )
        if rule is None:
            return False

        if rule.remaining_hits == 0:
            rule.enabled = False
            return False

        if rule.remaining_hits > 0:
            rule.remaining_hits -= 1
            if rule.remaining_hits == 0:
                rule.enabled = False

        if rule.created_by is not None:
            await write_audit_log(
                session,
                organization_id=organization_id,
                shop_id=shop_id,
                actor_id=rule.created_by,
                action="sandbox.fault.triggered",
                resource_type="sandbox_fault_rule",
                resource_id=rule.id,
                after_json={"scenario": "rerank_timeout", "remaining_hits": rule.remaining_hits},
            )
        return True


async def trigger_sandbox_seed(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org_admin: OrgAdminContext,
    settings: AppSettings,
    clock: BusinessClock,
) -> SandboxSeedResponse:
    from app.services.knowledge import build_embedding_client
    from app.services.seed_catalog import seed_catalog
    from app.services.seed_stage2 import APPROVER_USERNAME, seed_stage2_sandbox
    from app.services.seed_stage4 import seed_stage4_sandbox
    from app.services.seed_stage5a import seed_stage5a_sandbox
    from app.services.seed_stage5b import seed_stage5b_sandbox
    from app.services.seed_stage6 import seed_stage6_sandbox

    embedding_client = build_embedding_client(settings) if settings.dashscope_api_key else None

    async with session_factory.begin() as session:
        cat_res = await seed_catalog(session)
        s2_res = await seed_stage2_sandbox(session, f"{APPROVER_USERNAME}-sandbox-seed")
        s4_res = await seed_stage4_sandbox(session)
        s5a_res = await seed_stage5a_sandbox(session)
        s6_res = await seed_stage6_sandbox(session, "admin-seed-noop")

    s5b_res = await seed_stage5b_sandbox(session_factory, embedding_client=embedding_client)

    seeded: dict[str, object] = {
        "catalog": cat_res,
        "stage2": s2_res,
        "stage4": s4_res,
        "stage5a": s5a_res,
        "stage5b": s5b_res,
        "stage6": s6_res,
    }
    async with session_factory.begin() as session:
        await write_audit_log(
            session,
            organization_id=org_admin.organization_id,
            shop_id=org_admin.default_shop_id,
            actor_id=org_admin.user_id,
            action="sandbox.seed",
            resource_type="sandbox_seed",
            resource_id=org_admin.organization_id,
            after_json={"seeded": seeded},
            metadata_json={"scope": "organization"},
        )
        status = await get_sandbox_status(session, org_admin=org_admin, settings=settings, clock=clock)

    return SandboxSeedResponse(
        status=status,
        seeded=seeded,
        message="已完成沙箱全量测试数据幂等核对与补齐，已有演示基线保持不变。",
    )
