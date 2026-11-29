from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Approval, Job, PriceChangeRequest, Promotion, Refund
from app.schemas.jobs import JobType
from app.services.price_changes import (
    assert_price_change_transition,
    execute_approved_price_change,
)
from app.services.promotions import (
    activate_scheduled_promotion,
    assert_promotion_transition,
    complete_active_promotion,
    schedule_approved_promotion,
)
from app.services.refunds import assert_refund_transition, execute_approved_refund


@dataclass(frozen=True)
class SnapshotMeta:
    resource_no: str
    resource_name: str
    snapshot_amount: str | None


@dataclass(frozen=True)
class ResourceBrief:
    status: str | None
    failure_reason: str | None = None
    conflict_promotion_no: str | None = None


@dataclass(frozen=True)
class NotificationSpec:
    user_id: int
    category: Literal["approval", "promotion", "job", "refund", "price_change"]
    title: str
    content: str
    resource_type: str
    resource_id: int


@dataclass(frozen=True)
class ApprovalJobSpec:
    job_type: JobType
    idempotency_key: str
    payload: dict[str, Any]
    queued_message: str


@dataclass(frozen=True)
class JobExecutionOutcome:
    execution_status: str
    job_status: Literal["succeeded", "failed"]
    message: str
    notification: NotificationSpec | None = None


class ApprovableResourceHandler(Protocol):
    """可审批业务资源策略接口：统一封装审批裁决、快照摘要与后台作业执行差异。"""

    resource_type: str

    def extract_snapshot_meta(self, approval: Approval) -> SnapshotMeta: ...

    async def load_resource_brief(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        resource_id: int,
    ) -> ResourceBrief: ...

    async def load_for_decision(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        approval: Approval,
    ) -> Any: ...

    def assert_transition(self, resource: Any, next_status: str) -> None: ...

    def build_audit_state(
        self,
        resource: Any,
        *,
        approval_status: str,
        comment: str | None = None,
    ) -> dict[str, Any]: ...

    def build_decision_notification(
        self,
        *,
        approval: Approval,
        resource: Any,
        decision: str,
    ) -> NotificationSpec: ...

    def rejected_message(self) -> str: ...

    def build_job_spec(
        self,
        *,
        approval: Approval,
        resource: Any,
        actor_id: int,
    ) -> ApprovalJobSpec: ...

    async def execute_job(
        self,
        session: AsyncSession,
        *,
        job: Job,
        business_now: datetime,
    ) -> JobExecutionOutcome: ...


class PromotionApprovalHandler:
    resource_type = "promotion"

    def extract_snapshot_meta(self, approval: Approval) -> SnapshotMeta:
        snapshot = approval.payload_snapshot or {}
        resource_no = str(snapshot.get("promotion_no") or approval.resource_id)
        resource_name = str(snapshot.get("promotion_name") or "")
        snapshot_amount = str(snapshot["promotion_price"]) if "promotion_price" in snapshot else None
        return SnapshotMeta(
            resource_no=resource_no,
            resource_name=resource_name,
            snapshot_amount=snapshot_amount,
        )

    async def load_resource_brief(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        resource_id: int,
    ) -> ResourceBrief:
        promotion = await session.scalar(
            select(Promotion).where(Promotion.shop_id == shop_id, Promotion.id == resource_id)
        )
        if promotion is None:
            return ResourceBrief(status=None)
        return ResourceBrief(
            status=promotion.status,
            failure_reason=promotion.failure_reason,
            conflict_promotion_no=promotion.conflict_promotion_no,
        )

    async def load_for_decision(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        approval: Approval,
    ) -> Promotion:
        promotion = await session.scalar(
            select(Promotion)
            .where(Promotion.shop_id == shop_id, Promotion.id == approval.resource_id)
            .with_for_update()
        )
        if promotion is None:
            raise AppError(404, "PROMOTION_NOT_FOUND", "未找到关联的促销活动。", detail="Promotion not found")
        if promotion.version != approval.resource_version:
            raise AppError(
                409,
                "STALE_PROMOTION_VERSION",
                f"审批单版本（V{approval.resource_version}）与活动当前版本（V{promotion.version}）不一致。",
                detail="Approval version does not match current promotion version",
            )
        return promotion

    def assert_transition(self, resource: Promotion, next_status: str) -> None:
        assert_promotion_transition(resource.status, next_status)

    def build_audit_state(
        self,
        resource: Promotion,
        *,
        approval_status: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "approval_status": approval_status,
            "promotion_status": resource.status,
            "version": resource.version,
        }
        if comment is not None or approval_status != "pending":
            payload["comment"] = comment
        return payload

    def build_decision_notification(
        self,
        *,
        approval: Approval,
        resource: Promotion,
        decision: str,
    ) -> NotificationSpec:
        if decision == "reject":
            return NotificationSpec(
                user_id=approval.requester_id,
                category="approval",
                title=f"审批单 {approval.approval_no} 已驳回",
                content=f"{resource.name}（{resource.promotion_no}）被驳回：{approval.decision_comment}。",
                resource_type="promotion",
                resource_id=resource.id,
            )
        return NotificationSpec(
            user_id=approval.requester_id,
            category="approval",
            title=f"审批单 {approval.approval_no} 已批准",
            content=f"{resource.name}（{resource.promotion_no} · V{resource.version}）已获批，即将复核并排期。",
            resource_type="promotion",
            resource_id=resource.id,
        )

    def rejected_message(self) -> str:
        return "已驳回该促销方案，运营可在活动详情中修订 V2 后重新提交审批。"

    def build_job_spec(
        self,
        *,
        approval: Approval,
        resource: Promotion,
        actor_id: int,
    ) -> ApprovalJobSpec:
        return ApprovalJobSpec(
            job_type="promotion_schedule",
            idempotency_key=f"promotion-schedule-{resource.id}-v{approval.resource_version}",
            payload={
                "promotion_id": resource.id,
                "promotion_no": resource.promotion_no,
                "promotion_name": resource.name,
                "approval_id": approval.id,
                "approval_no": approval.approval_no,
                "requester_id": approval.requester_id,
                "actor_id": actor_id,
            },
            queued_message="审批已通过，排期任务 {job_no} 已入队等待后台复核与排期。",
        )

    async def execute_job(
        self,
        session: AsyncSession,
        *,
        job: Job,
        business_now: datetime,
    ) -> JobExecutionOutcome:
        promotion = await session.scalar(
            select(Promotion).where(Promotion.shop_id == job.shop_id, Promotion.id == job.resource_id)
        )
        if promotion is None:
            raise AppError(404, "PROMOTION_NOT_FOUND", "关联促销活动不存在。", detail="Promotion not found")

        actor_id = int(job.payload.get("actor_id") or promotion.created_by)
        if job.job_type == "promotion_schedule":
            schedule_status, msg = await schedule_approved_promotion(
                session,
                organization_id=job.organization_id,
                shop_id=job.shop_id,
                promotion_id=job.resource_id,
                expected_version=job.resource_version,
                actor_id=actor_id,
                business_now=business_now,
            )
            if schedule_status == "scheduled":
                return JobExecutionOutcome(
                    execution_status=schedule_status,
                    job_status="succeeded",
                    message=msg,
                    notification=NotificationSpec(
                        user_id=promotion.created_by,
                        category="promotion",
                        title=f"促销活动 {promotion.promotion_no} 已成功排期",
                        content=msg,
                        resource_type="promotion",
                        resource_id=promotion.id,
                    ),
                )
            return JobExecutionOutcome(
                execution_status=schedule_status,
                job_status="failed",
                message=msg,
                notification=NotificationSpec(
                    user_id=promotion.created_by,
                    category="promotion",
                    title=f"促销活动 {promotion.promotion_no} 复核失败",
                    content=f"{msg} 请前往促销详情修订方案并重新送审。",
                    resource_type="promotion",
                    resource_id=promotion.id,
                ),
            )

        if job.job_type == "promotion_activate":
            activate_status, msg = await activate_scheduled_promotion(
                session,
                organization_id=job.organization_id,
                shop_id=job.shop_id,
                promotion_id=job.resource_id,
                actor_id=actor_id,
                business_now=business_now,
            )
            return JobExecutionOutcome(
                execution_status=activate_status,
                job_status="succeeded",
                message=msg,
            )

        if job.job_type == "promotion_complete":
            complete_status, msg = await complete_active_promotion(
                session,
                organization_id=job.organization_id,
                shop_id=job.shop_id,
                promotion_id=job.resource_id,
                actor_id=actor_id,
                business_now=business_now,
            )
            return JobExecutionOutcome(
                execution_status=complete_status,
                job_status="succeeded",
                message=msg,
            )

        raise AppError(400, "UNSUPPORTED_JOB_TYPE", f"不支持的任务类型 {job.job_type}。")


class RefundApprovalHandler:
    resource_type = "refund"

    def extract_snapshot_meta(self, approval: Approval) -> SnapshotMeta:
        snapshot = approval.payload_snapshot or {}
        resource_no = str(snapshot.get("refund_no") or approval.resource_id)
        order_no = str(snapshot.get("order_no") or "")
        reason = str(snapshot.get("reason") or "")
        resource_name = f"{order_no} · {reason}" if order_no and reason else (order_no or reason)
        snapshot_amount = str(snapshot["amount"]) if "amount" in snapshot else None
        return SnapshotMeta(
            resource_no=resource_no,
            resource_name=resource_name,
            snapshot_amount=snapshot_amount,
        )

    async def load_resource_brief(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        resource_id: int,
    ) -> ResourceBrief:
        refund = await session.scalar(
            select(Refund).where(Refund.shop_id == shop_id, Refund.id == resource_id)
        )
        if refund is None:
            return ResourceBrief(status=None)
        return ResourceBrief(status=refund.status, failure_reason=refund.failure_reason)

    async def load_for_decision(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        approval: Approval,
    ) -> Refund:
        refund = await session.scalar(
            select(Refund)
            .where(Refund.shop_id == shop_id, Refund.id == approval.resource_id)
            .with_for_update()
        )
        if refund is None:
            raise AppError(404, "REFUND_NOT_FOUND", "未找到关联的退款申请。", detail="Refund not found")
        return refund

    def assert_transition(self, resource: Refund, next_status: str) -> None:
        assert_refund_transition(resource.status, next_status)

    def build_audit_state(
        self,
        resource: Refund,
        *,
        approval_status: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "approval_status": approval_status,
            "refund_status": resource.status,
        }
        if comment is not None or approval_status != "pending":
            payload["comment"] = comment
        return payload

    def build_decision_notification(
        self,
        *,
        approval: Approval,
        resource: Refund,
        decision: str,
    ) -> NotificationSpec:
        snapshot = approval.payload_snapshot or {}
        order_no = str(snapshot.get("order_no") or resource.order_id)
        if decision == "reject":
            return NotificationSpec(
                user_id=approval.requester_id,
                category="approval",
                title=f"审批单 {approval.approval_no} 已驳回",
                content=f"退款申请 {resource.refund_no}（订单 {order_no}）被驳回：{approval.decision_comment}。",
                resource_type="refund",
                resource_id=resource.id,
            )
        return NotificationSpec(
            user_id=approval.requester_id,
            category="approval",
            title=f"审批单 {approval.approval_no} 已批准",
            content=(
                f"退款申请 {resource.refund_no}（订单 {order_no} · ¥{resource.amount:.2f}）已获批，"
                "即将复核并执行。"
            ),
            resource_type="refund",
            resource_id=resource.id,
        )

    def rejected_message(self) -> str:
        return "已驳回该退款申请，订单实付与可退余额未发生变化。"

    def build_job_spec(
        self,
        *,
        approval: Approval,
        resource: Refund,
        actor_id: int,
    ) -> ApprovalJobSpec:
        snapshot = approval.payload_snapshot or {}
        order_no = str(snapshot.get("order_no") or resource.order_id)
        return ApprovalJobSpec(
            job_type="refund_execute",
            idempotency_key=f"refund-execute-{resource.id}",
            payload={
                "refund_id": resource.id,
                "refund_no": resource.refund_no,
                "order_id": resource.order_id,
                "order_no": order_no,
                "amount": str(resource.amount),
                "reason": resource.reason,
                "approval_id": approval.id,
                "approval_no": approval.approval_no,
                "requester_id": approval.requester_id,
                "actor_id": actor_id,
            },
            queued_message="审批已通过，退款执行任务 {job_no} 已入队等待后台复核并执行。",
        )

    async def execute_job(
        self,
        session: AsyncSession,
        *,
        job: Job,
        business_now: datetime,
    ) -> JobExecutionOutcome:
        refund = await session.scalar(
            select(Refund).where(Refund.shop_id == job.shop_id, Refund.id == job.resource_id)
        )
        if refund is None:
            raise AppError(404, "REFUND_NOT_FOUND", "关联退款单不存在。", detail="Refund not found")
        if job.job_type != "refund_execute":
            raise AppError(400, "UNSUPPORTED_JOB_TYPE", f"不支持的任务类型 {job.job_type}。")

        actor_id = int(job.payload.get("actor_id") or refund.requester_id)
        exec_status, msg = await execute_approved_refund(
            session,
            organization_id=job.organization_id,
            shop_id=job.shop_id,
            refund_id=job.resource_id,
            actor_id=actor_id,
            business_now=business_now,
        )
        if exec_status == "succeeded":
            return JobExecutionOutcome(
                execution_status=exec_status,
                job_status="succeeded",
                message=msg,
                notification=NotificationSpec(
                    user_id=refund.requester_id,
                    category="refund",
                    title=f"退款单 {refund.refund_no} 已完成退款",
                    content=msg,
                    resource_type="refund",
                    resource_id=refund.id,
                ),
            )
        return JobExecutionOutcome(
            execution_status=exec_status,
            job_status="failed",
            message=msg,
            notification=NotificationSpec(
                user_id=refund.requester_id,
                category="refund",
                title=f"退款单 {refund.refund_no} 执行复核失败",
                content=f"{msg} 请前往退款或订单详情核实最新状态。",
                resource_type="refund",
                resource_id=refund.id,
            ),
        )


class PriceChangeApprovalHandler:
    resource_type = "price_change"

    def extract_snapshot_meta(self, approval: Approval) -> SnapshotMeta:
        snapshot = approval.payload_snapshot or {}
        resource_no = str(snapshot.get("request_no") or approval.resource_id)
        sku_code = str(snapshot.get("sku_code") or "")
        product_name = str(snapshot.get("product_name") or "")
        resource_name = f"{sku_code} · {product_name}" if sku_code and product_name else (sku_code or product_name)
        snapshot_amount = str(snapshot["new_price"]) if "new_price" in snapshot else None
        return SnapshotMeta(
            resource_no=resource_no,
            resource_name=resource_name,
            snapshot_amount=snapshot_amount,
        )

    async def load_resource_brief(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        resource_id: int,
    ) -> ResourceBrief:
        price_req = await session.scalar(
            select(PriceChangeRequest).where(
                PriceChangeRequest.shop_id == shop_id, PriceChangeRequest.id == resource_id
            )
        )
        if price_req is None:
            return ResourceBrief(status=None)
        return ResourceBrief(status=price_req.status, failure_reason=price_req.failure_reason)

    async def load_for_decision(
        self,
        session: AsyncSession,
        *,
        shop_id: int,
        approval: Approval,
    ) -> PriceChangeRequest:
        req = await session.scalar(
            select(PriceChangeRequest)
            .where(PriceChangeRequest.shop_id == shop_id, PriceChangeRequest.id == approval.resource_id)
            .with_for_update()
        )
        if req is None:
            raise AppError(404, "PRICE_CHANGE_NOT_FOUND", "未找到关联的调价申请。", detail="Price change not found")
        return req

    def assert_transition(self, resource: PriceChangeRequest, next_status: str) -> None:
        assert_price_change_transition(resource.status, next_status)

    def build_audit_state(
        self,
        resource: PriceChangeRequest,
        *,
        approval_status: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "approval_status": approval_status,
            "price_change_status": resource.status,
        }
        if comment is not None or approval_status != "pending":
            payload["comment"] = comment
        return payload

    def build_decision_notification(
        self,
        *,
        approval: Approval,
        resource: PriceChangeRequest,
        decision: str,
    ) -> NotificationSpec:
        snapshot = approval.payload_snapshot or {}
        sku_code = str(snapshot.get("sku_code") or resource.sku_id)
        if decision == "reject":
            return NotificationSpec(
                user_id=approval.requester_id,
                category="approval",
                title=f"审批单 {approval.approval_no} 已驳回",
                content=f"调价申请 {resource.request_no}（{sku_code}）被驳回：{approval.decision_comment}。",
                resource_type="price_change",
                resource_id=resource.id,
            )
        return NotificationSpec(
            user_id=approval.requester_id,
            category="approval",
            title=f"审批单 {approval.approval_no} 已批准",
            content=(
                f"调价申请 {resource.request_no}（{sku_code} · ¥{resource.old_price:.2f} → "
                f"¥{resource.new_price:.2f}）已获批，即将复核售价并执行调价。"
            ),
            resource_type="price_change",
            resource_id=resource.id,
        )

    def rejected_message(self) -> str:
        return "已驳回该调价申请，商品当前售价保持不变。"

    def build_job_spec(
        self,
        *,
        approval: Approval,
        resource: PriceChangeRequest,
        actor_id: int,
    ) -> ApprovalJobSpec:
        snapshot = approval.payload_snapshot or {}
        sku_code = str(snapshot.get("sku_code") or resource.sku_id)
        return ApprovalJobSpec(
            job_type="price_change_execute",
            idempotency_key=f"price-change-execute-{resource.id}",
            payload={
                "price_change_id": resource.id,
                "request_no": resource.request_no,
                "sku_code": sku_code,
                "old_price": str(resource.old_price),
                "new_price": str(resource.new_price),
                "reason": resource.reason,
                "approval_id": approval.id,
                "approval_no": approval.approval_no,
                "requester_id": approval.requester_id,
                "actor_id": actor_id,
            },
            queued_message="审批已通过，调价执行任务 {job_no} 已入队等待后台复核并生效。",
        )

    async def execute_job(
        self,
        session: AsyncSession,
        *,
        job: Job,
        business_now: datetime,
    ) -> JobExecutionOutcome:
        req = await session.scalar(
            select(PriceChangeRequest).where(
                PriceChangeRequest.shop_id == job.shop_id, PriceChangeRequest.id == job.resource_id
            )
        )
        if req is None:
            raise AppError(404, "PRICE_CHANGE_NOT_FOUND", "关联调价申请不存在。", detail="Price change not found")
        if job.job_type != "price_change_execute":
            raise AppError(400, "UNSUPPORTED_JOB_TYPE", f"不支持的任务类型 {job.job_type}。")

        actor_id = int(job.payload.get("actor_id") or req.requester_id)
        exec_status, msg = await execute_approved_price_change(
            session,
            organization_id=job.organization_id,
            shop_id=job.shop_id,
            request_id=job.resource_id,
            actor_id=actor_id,
            business_now=business_now,
        )
        if exec_status == "succeeded":
            return JobExecutionOutcome(
                execution_status=exec_status,
                job_status="succeeded",
                message=msg,
                notification=NotificationSpec(
                    user_id=req.requester_id,
                    category="price_change",
                    title=f"调价单 {req.request_no} 已执行生效",
                    content=msg,
                    resource_type="price_change",
                    resource_id=req.id,
                ),
            )
        return JobExecutionOutcome(
            execution_status=exec_status,
            job_status="failed",
            message=msg,
            notification=NotificationSpec(
                user_id=req.requester_id,
                category="price_change",
                title=f"调价单 {req.request_no} 执行复核失败",
                content=f"{msg} 请核对当前售价后按最新价格重新发起调价。",
                resource_type="price_change",
                resource_id=req.id,
            ),
        )


APPROVABLE_RESOURCE_REGISTRY: dict[str, ApprovableResourceHandler] = {}


def register_approval_handler(handler: ApprovableResourceHandler) -> None:
    APPROVABLE_RESOURCE_REGISTRY[handler.resource_type] = handler


def get_approval_handler(resource_type: str) -> ApprovableResourceHandler | None:
    return APPROVABLE_RESOURCE_REGISTRY.get(resource_type)


register_approval_handler(PromotionApprovalHandler())
register_approval_handler(RefundApprovalHandler())
register_approval_handler(PriceChangeApprovalHandler())
