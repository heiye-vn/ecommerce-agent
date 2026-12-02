from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query

from app.api.auth import (
    AuthorizedShop,
    Clock,
    Database,
    OperatorShop,
    SessionFactory,
    reject_cross_origin,
)
from app.core.errors import AppError
from app.schemas.refunds import (
    RefundCreateRequest,
    RefundDetail,
    RefundStatus,
    RefundSubmitResponse,
    RefundSummary,
)
from app.services import agent_workflows
from app.services import refunds as refund_service

router = APIRouter(prefix="/api/shops/{shop_id}/refunds", tags=["refunds"])
IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.get("")
async def get_refunds(
    shop: AuthorizedShop,
    session: Database,
    status: Annotated[RefundStatus | None, Query()] = None,
) -> list[RefundSummary]:
    return await refund_service.list_refunds(session, shop_id=shop.id, status=status)


@router.post("", dependencies=[Depends(reject_cross_origin)])
async def create_refund(
    payload: RefundCreateRequest,
    shop: OperatorShop,
    session_factory: SessionFactory,
    clock: Clock,
    idempotency_key: IdempotencyHeader = None,
) -> RefundSubmitResponse:
    async with session_factory.begin() as session:
        business_day = await clock.resolve_business_date(session, shop.timezone)
        result = await refund_service.submit_refund(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            shop_name=shop.name,
            actor_id=shop.user_id,
            business_day=business_day,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    await agent_workflows.maybe_start_workflow_from_idempotency_key(
        session_factory,
        idempotency_key=idempotency_key,
        shop_id=shop.id,
        actor_id=shop.user_id,
        approval_id=result.approval_id,
        approval_no=result.approval_no,
        resource_type="refund",
        resource_no=result.refund_no,
        summary=(
            f"退款单 {result.refund_no}（订单 {result.order_no} · ¥{result.amount:.2f}）"
            f"已提交审批单 {result.approval_no}，等待人工审批。"
        ),
    )
    return result


@router.get("/{refund_id}")
async def get_refund(
    shop: AuthorizedShop,
    session: Database,
    refund_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> RefundDetail:
    detail = await refund_service.get_refund_detail(session, shop_id=shop.id, refund_id=refund_id)
    if detail is None:
        raise AppError(404, "REFUND_NOT_FOUND", "当前店铺没有找到该退款单。", detail="Refund not found")
    return detail


@router.post("/{refund_id}/cancel", dependencies=[Depends(reject_cross_origin)])
async def cancel_refund_route(
    shop: OperatorShop,
    session_factory: SessionFactory,
    refund_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> RefundDetail:
    async with session_factory.begin() as session:
        detail = await refund_service.cancel_refund(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            refund_id=refund_id,
            actor_id=shop.user_id,
            actor_roles=shop.roles,
        )
    await agent_workflows.maybe_cancel_workflow(
        session_factory,
        shop_id=shop.id,
        approval_id=detail.approval_id,
    )
    return detail
