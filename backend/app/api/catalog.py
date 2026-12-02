from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.api.auth import AuthorizedShop, Clock, Database, OperatorShop, reject_cross_origin
from app.schemas.catalog import CatalogHealthResponse, CatalogSku, CatalogSkuDetail, CatalogSkuUpdateRequest
from app.services.catalog import (
    get_catalog_health_and_replenishment,
    get_sku_detail,
    list_skus,
    update_sku_profile,
)

router = APIRouter(prefix="/api/shops", tags=["catalog"])


@router.get("/{shop_id}/catalog")
async def get_catalog(shop: AuthorizedShop, session: Database) -> list[CatalogSku]:
    return await list_skus(session, shop.id)


@router.get("/{shop_id}/catalog/health")
async def get_catalog_health(
    shop: AuthorizedShop,
    session: Database,
    clock: Clock,
    days: int = Query(default=7, ge=1, le=90),
    safety_days: int = Query(default=14, ge=1, le=90),
) -> CatalogHealthResponse:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await get_catalog_health_and_replenishment(
        session,
        shop_id=shop.id,
        as_of=business_day,
        days=days,
        safety_days=safety_days,
    )


@router.get("/{shop_id}/catalog/{sku_id}")
async def get_catalog_sku_detail(
    shop: AuthorizedShop,
    session: Database,
    clock: Clock,
    sku_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> CatalogSkuDetail:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await get_sku_detail(
        session,
        shop_id=shop.id,
        sku_id=sku_id,
        as_of=business_day,
        timezone_name=shop.timezone,
    )


@router.patch("/{shop_id}/catalog/{sku_id}", dependencies=[Depends(reject_cross_origin)])
async def patch_catalog_sku_profile(
    payload: CatalogSkuUpdateRequest,
    shop: OperatorShop,
    session: Database,
    clock: Clock,
    sku_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> CatalogSkuDetail:
    business_day = await clock.resolve_business_date(session, shop.timezone)
    return await update_sku_profile(
        session,
        organization_id=shop.organization_id,
        shop_id=shop.id,
        sku_id=sku_id,
        actor_id=shop.user_id,
        as_of=business_day,
        timezone_name=shop.timezone,
        payload=payload,
    )