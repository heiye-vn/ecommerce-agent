from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path

from app.api.auth import (
    AuthorizedShop,
    Clock,
    Database,
    OperatorShop,
    SessionFactory,
    reject_cross_origin,
)
from app.core.errors import AppError
from app.schemas.analytics import PromotionReviewResponse
from app.schemas.promotions import (
    PromotionCreateRequest,
    PromotionDetail,
    PromotionPreviewCheckRequest,
    PromotionPreviewCheckResponse,
    PromotionReviseRequest,
    PromotionSubmitResponse,
    PromotionSummary,
)
from app.services import agent_workflows
from app.services import analytics as analytics_service
from app.services import promotions as promotion_service

router = APIRouter(prefix="/api/shops/{shop_id}/promotions", tags=["promotions"])
IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.get("")
async def get_promotions(shop: AuthorizedShop, session: Database) -> list[PromotionSummary]:
    return await promotion_service.list_promotions(session, shop_id=shop.id)


@router.post("/preview-check", dependencies=[Depends(reject_cross_origin)])
async def preview_check_promotion_route(
    payload: PromotionPreviewCheckRequest,
    shop: AuthorizedShop,
    session: Database,
    clock: Clock,
) -> PromotionPreviewCheckResponse:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await promotion_service.preview_check_promotion(
        session,
        shop_id=shop.id,
        timezone_name=shop.timezone,
        business_day=business_day,
        payload=payload,
    )


@router.post("/draft", dependencies=[Depends(reject_cross_origin)])
async def save_promotion_draft_route(
    payload: PromotionCreateRequest,
    shop: OperatorShop,
    session: Database,
    clock: Clock,
) -> PromotionDetail:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await promotion_service.save_promotion_draft(
        session,
        organization_id=shop.organization_id,
        shop_id=shop.id,
        timezone_name=shop.timezone,
        actor_id=shop.user_id,
        business_day=business_day,
        payload=payload,
    )


@router.post("/{promotion_id}/submit", dependencies=[Depends(reject_cross_origin)])
async def submit_draft_promotion_route(
    shop: OperatorShop,
    session_factory: SessionFactory,
    clock: Clock,
    promotion_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
    payload: PromotionCreateRequest | None = None,
    idempotency_key: IdempotencyHeader = None,
) -> PromotionSubmitResponse:
    async with session_factory.begin() as session:
        business_day = await clock.resolve_business_date(session, shop.timezone)
        result = await promotion_service.submit_draft_promotion(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            shop_name=shop.name,
            timezone_name=shop.timezone,
            promotion_id=promotion_id,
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
        resource_type="promotion",
        resource_no=result.promotion_no,
        summary=(
            f"促销活动 {result.promotion_no}（V{result.version}，{result.sku_code} "
            f"促销价 ¥{result.promotion_price:.2f}）已提交审批单 {result.approval_no}，等待人工审批。"
        ),
    )
    return result


@router.post("", dependencies=[Depends(reject_cross_origin)])
async def create_promotion(
    payload: PromotionCreateRequest,
    shop: OperatorShop,
    session_factory: SessionFactory,
    clock: Clock,
    idempotency_key: IdempotencyHeader = None,
) -> PromotionSubmitResponse:
    async with session_factory.begin() as session:
        business_day = await clock.resolve_business_date(session, shop.timezone)
        result = await promotion_service.submit_promotion(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            shop_name=shop.name,
            timezone_name=shop.timezone,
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
        resource_type="promotion",
        resource_no=result.promotion_no,
        summary=(
            f"促销活动 {result.promotion_no}（V{result.version}，{result.sku_code} "
            f"促销价 ¥{result.promotion_price:.2f}）已提交审批单 {result.approval_no}，等待人工审批。"
        ),
    )
    return result


@router.get("/{promotion_id}/review")
async def get_promotion_review_route(
    shop: AuthorizedShop,
    session: Database,
    promotion_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> PromotionReviewResponse:
    return await analytics_service.get_promotion_review(
        session, shop_id=shop.id, promotion_id=promotion_id
    )


@router.get("/{promotion_id}")
async def get_promotion(
    shop: AuthorizedShop,
    session: Database,
    promotion_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> PromotionDetail:
    detail = await promotion_service.get_promotion_detail(
        session, shop_id=shop.id, promotion_id=promotion_id
    )
    if detail is None:
        raise AppError(404, "PROMOTION_NOT_FOUND", "当前店铺没有找到该促销活动。", detail="Promotion not found")
    return detail


@router.post("/{promotion_id}/cancel", dependencies=[Depends(reject_cross_origin)])
async def cancel_promotion_route(
    shop: OperatorShop,
    session_factory: SessionFactory,
    promotion_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> PromotionDetail:
    async with session_factory.begin() as session:
        detail = await promotion_service.cancel_promotion(
            session,
            organization_id=shop.organization_id,
            shop_id=shop.id,
            promotion_id=promotion_id,
            actor_id=shop.user_id,
            actor_roles=shop.roles,
        )
    await agent_workflows.maybe_cancel_workflow(
        session_factory,
        shop_id=shop.id,
        approval_id=detail.latest_approval_id,
    )
    return detail


@router.post("/{promotion_id}/revise", dependencies=[Depends(reject_cross_origin)])
async def revise_promotion_route(
    payload: PromotionReviseRequest,
    shop: OperatorShop,
    session: Database,
    clock: Clock,
    promotion_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
    idempotency_key: IdempotencyHeader = None,
) -> PromotionSubmitResponse:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await promotion_service.revise_promotion(
        session,
        organization_id=shop.organization_id,
        shop_id=shop.id,
        shop_name=shop.name,
        timezone_name=shop.timezone,
        promotion_id=promotion_id,
        actor_id=shop.user_id,
        business_day=business_day,
        payload=payload,
        idempotency_key=idempotency_key,
    )
