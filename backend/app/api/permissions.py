from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.api.auth import Database, OrgAdmin, reject_cross_origin
from app.models.org import Role
from app.schemas.permissions import (
    OrgMemberCreateRequest,
    OrgMemberItem,
    OrgMemberListResponse,
    OrgMemberUpdateRequest,
    OrgShopListResponse,
)
from app.services import permissions as permission_service

router = APIRouter(prefix="/api/org", tags=["permissions"])


@router.get("/members")
async def get_org_members(
    admin: OrgAdmin,
    session: Database,
    keyword: Annotated[str | None, Query(max_length=120)] = None,
    role: Annotated[Role | None, Query()] = None,
    shop_id: Annotated[int | None, Query(gt=0)] = None,
) -> OrgMemberListResponse:
    return await permission_service.list_org_members(
        session,
        organization_id=admin.organization_id,
        keyword=keyword,
        role=role,
        shop_id=shop_id,
    )


@router.get("/shops")
async def get_org_shops(
    admin: OrgAdmin,
    session: Database,
) -> OrgShopListResponse:
    return await permission_service.list_org_shops(session, organization_id=admin.organization_id)


@router.post("/members", dependencies=[Depends(reject_cross_origin)])
async def create_org_member(
    payload: OrgMemberCreateRequest,
    admin: OrgAdmin,
    session: Database,
) -> OrgMemberItem:
    return await permission_service.create_org_member(session, org_admin=admin, payload=payload)


@router.patch("/members/{user_id}", dependencies=[Depends(reject_cross_origin)])
async def update_org_member(
    payload: OrgMemberUpdateRequest,
    admin: OrgAdmin,
    session: Database,
    user_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> OrgMemberItem:
    return await permission_service.update_org_member(
        session, org_admin=admin, user_id=user_id, payload=payload
    )
