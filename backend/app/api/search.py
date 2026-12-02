from typing import Annotated

from fastapi import APIRouter, Query

from app.api.auth import AuthorizedShop, Database
from app.schemas.search import WorkspaceSearchResponse
from app.services.search import search_workspace_entities

router = APIRouter(prefix="/api/shops/{shop_id}", tags=["search"])


@router.get("/search")
async def search_shop_entities(
    shop: AuthorizedShop,
    session: Database,
    q: Annotated[str, Query(max_length=120)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> WorkspaceSearchResponse:
    return await search_workspace_entities(session, shop_id=shop.id, keyword=q, limit=limit)