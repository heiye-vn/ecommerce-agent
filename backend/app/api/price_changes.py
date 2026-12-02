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
from app.schemas.price_changes import (
    PriceChangeCreateRequest,
    PriceChangeDetail,
    PriceChangeStatus,
    PriceChangeSubmitResponse,
    PriceChangeSummary,
    PriceHistoryItem,
)
from app.services import agent_workflows
from app.services import price_changes as price_change_service

router = APIRouter(prefix="/api/shops/{shop_id}/price-changes", tags=["price-changes"])
IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.get("")
async def get_price_changes(
    shop: AuthorizedShop,
    session: Database,
    sku_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    status: Annotated[PriceChangeStatus | None, Query()] = None,
) -> list[PriceChangeSummary]:
    return await price_change_service.list_price_changes(
        session, shop_id=shop.id, sku_code=sku_code, status=status
    )


@router.get("/histories")
async def get_price_histories(
    shop: AuthorizedShop,
    session: Database,
    sku_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> list[PriceHistoryItem]:
    return await price_change_service.list_price_histories(session, shop_id=shop.id, sku_code=sku_code)


@router.post("", dependencies=[Depends(reject_cross_origin)])
async def create_price_change(
    payload: PriceChangeCreateRequest,
    shop: OperatorShop,
    session_factory: SessionFactory,
    clock: Clock,
    idempotency_key: IdempotencyHeader = None,
) -> PriceChangeSubmitResponse:
    async with session_factory.begin() as session:
        business_day = await clock.resolve_business_date(session, shop.timezone)
        result = await price_change_service.submit_price_change(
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
        resource_type="price_change",
        resource_no=result.request_no,
        summary=(
            f"调价申请 {result.request_no}（{result.sku_code} 目标价 ¥{result.new_price:.2f}）"
            f"已提交审批单 {result.approval_no}，等待人工审批。"
        ),
    )
    return result


@router.get("/{request_id}")
async def get_price_change(
    shop: AuthorizedShop,
    session: Database,
    request_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> PriceChangeDetail:
    detail = await price_change_service.get_price_change_detail(
        session, shop_id=shop.id, request_id=request_id
    )
    if detail is None:
        raise AppError(404, "PRICE_CHANGE_NOT_FOUND", "当前店铺没有找到该调价申请。", detail="Price change not found")
    return detail


@router.post("/{request_id}/cancel", dependencies=[Depends(reject_cross_origin)])
async def cancel_price_change_route(
    shop: OperatorShop,
    session_factory: SessionFactory,
    request_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> PriceChangeDetail:
    async with session_factory.begin() as session:
        detail = await price_change_service.cancel_price_change(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            request_id=request_id,
            actor_id=shop.user_id,
            actor_roles=shop.roles,
        )
    await agent_workflows.maybe_cancel_workflow(
        session_factory,
        shop_id=shop.id,
        approval_id=detail.approval_id,
    )
    return detail
