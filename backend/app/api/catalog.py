from fastapi import APIRouter, Query

from app.api.auth import AuthorizedShop, Clock, Database
from app.schemas.catalog import CatalogHealthResponse, CatalogSku
from app.services.catalog import get_catalog_health_and_replenishment, list_skus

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
