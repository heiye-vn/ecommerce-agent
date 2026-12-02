from collections import defaultdict
from typing import Literal, cast

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.errors import AppError
from app.core.security import PASSWORD_HASHER
from app.models import Membership, Organization, Role, Shop, Sku, User
from app.schemas.auth import OrgAdminContext
from app.schemas.permissions import (
    MemberScopeItem,
    OrgMemberCreateRequest,
    OrgMemberItem,
    OrgMemberListResponse,
    OrgMemberUpdateRequest,
    OrgShopListResponse,
    OrgShopOverviewItem,
)
from app.services.audit import write_audit_log

ROLE_METADATA: dict[Role, tuple[str, list[str], str, list[str]]] = {
    Role.ADMIN: (
        "组织管理员",
        ["管理组织成员、固定角色与店铺授权", "配置本地业务沙箱时钟与故障注入", "查看全组织经营、任务、审计与知识库"],
        "未指定店铺代表组织级权限，可覆盖旗下全部活跃店铺",
        ["不可自审本人提交的高风险审批单"],
    ),
    Role.OPERATOR: (
        "店铺运营",
        ["使用运营 Agent 查数、生成促销/调价/退款方案", "提交审批、管理商品/库存、上传与重建知识库"],
        "仅限已授权店铺内的商品、订单、促销与任务",
        ["不可批准或驳回任何审批单", "不可管理组织成员或进入沙箱管理"],
    ),
    Role.APPROVER: (
        "店铺审批员",
        ["查看已授权店铺审批材料快照与数据依据", "批准或驳回他人发起的促销、调价、退款审批"],
        "仅限已授权店铺内的审批队列与只读业务数据",
        ["不可审批本人发起的申请", "不可重复裁决已处理审批单", "不可进入沙箱管理"],
    ),
}


def _pick_primary_role(roles: list[Role]) -> Role:
    for candidate in (Role.ADMIN, Role.OPERATOR, Role.APPROVER):
        if candidate in roles:
            return candidate
    return Role.OPERATOR


async def _validate_shop_ids(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_ids: list[int],
) -> list[int]:
    unique_ids = list(dict.fromkeys(shop_ids))
    if not unique_ids:
        raise AppError(422, "SHOP_SCOPE_REQUIRED", "指定店铺范围时请至少选择一个授权店铺。", detail="shop_ids required")
    found_ids = set(
        (
            await session.scalars(
                select(Shop.id).where(
                    Shop.organization_id == organization_id,
                    Shop.id.in_(unique_ids),
                    Shop.status == "active",
                )
            )
        ).all()
    )
    if found_ids != set(unique_ids):
        raise AppError(
            404,
            "SHOP_NOT_FOUND",
            "存在无效或不属于当前组织的店铺编号。",
            detail="Invalid shop_ids",
        )
    return unique_ids


async def _load_member_item(
    session: AsyncSession,
    *,
    organization_id: int,
    user: User,
    shop_names: dict[int, str],
) -> OrgMemberItem:
    memberships = list(
        (
            await session.scalars(
                select(Membership)
                .where(
                    Membership.organization_id == organization_id,
                    Membership.user_id == user.id,
                )
                .order_by(Membership.shop_id.asc().nulls_first(), Membership.id.asc())
            )
        ).all()
    )
    roles = [m.role for m in memberships]
    primary_role = _pick_primary_role(roles)
    role_label, capabilities, boundary, forbidden = ROLE_METADATA[primary_role]
    has_org_scope = any(m.shop_id is None for m in memberships)
    scope_type: Literal["org", "shops"] = "org" if has_org_scope else "shops"
    shop_ids = sorted({m.shop_id for m in memberships if m.shop_id is not None})
    scopes = [
        MemberScopeItem(
            shop_id=m.shop_id,
            shop_name="组织级 · 全部店铺" if m.shop_id is None else shop_names.get(m.shop_id, f"店铺 #{m.shop_id}"),
            role=m.role,
        )
        for m in memberships
    ]
    if has_org_scope:
        scope_summary = "组织级 · 全部店铺"
    elif shop_ids:
        scope_summary = "、".join(shop_names.get(sid, f"店铺 #{sid}") for sid in shop_ids)
    else:
        scope_summary = "未授权店铺"
    return OrgMemberItem(
        user_id=user.id,
        username=user.username or f"user-{user.id}",
        name=user.name,
        status=user.status,
        primary_role=primary_role,
        role_label=role_label,
        scope_type=scope_type,
        scope_summary=scope_summary,
        shop_ids=shop_ids,
        scopes=scopes,
        capabilities=capabilities,
        data_boundary=boundary,
        forbidden_actions=forbidden,
    )


async def list_org_members(
    session: AsyncSession,
    *,
    organization_id: int,
    keyword: str | None = None,
    role: Role | None = None,
    shop_id: int | None = None,
) -> OrgMemberListResponse:
    org = await session.scalar(select(Organization).where(Organization.id == organization_id))
    org_name = org.name if org else f"组织 #{organization_id}"

    shop_rows = (
        await session.execute(
            select(Shop.id, Shop.name).where(Shop.organization_id == organization_id).order_by(Shop.id.asc())
        )
    ).all()
    shop_names = {sid: sname for sid, sname in shop_rows}

    member_user_ids = list(
        dict.fromkeys(
            (
                await session.scalars(
                    select(Membership.user_id)
                    .where(Membership.organization_id == organization_id)
                    .order_by(Membership.user_id.asc())
                )
            ).all()
        )
    )
    if not member_user_ids:
        return OrgMemberListResponse(organization_id=organization_id, organization_name=org_name, items=[])

    users = list(
        (
            await session.scalars(
                select(User).where(User.id.in_(member_user_ids)).order_by(User.id.asc())
            )
        ).all()
    )
    items: list[OrgMemberItem] = []
    kw_lower = keyword.strip().lower() if keyword and keyword.strip() else None
    for user in users:
        item = await _load_member_item(
            session, organization_id=organization_id, user=user, shop_names=shop_names
        )
        if kw_lower and kw_lower not in item.name.lower() and kw_lower not in item.username.lower():
            continue
        if role is not None and all(sc.role != role for sc in item.scopes):
            continue
        if shop_id is not None and item.scope_type != "org" and shop_id not in item.shop_ids:
            continue
        items.append(item)

    return OrgMemberListResponse(
        organization_id=organization_id,
        organization_name=org_name,
        items=items,
    )


async def list_org_shops(
    session: AsyncSession,
    *,
    organization_id: int,
) -> OrgShopListResponse:
    org = await session.scalar(select(Organization).where(Organization.id == organization_id))
    org_name = org.name if org else f"组织 #{organization_id}"

    shops = list(
        (
            await session.scalars(
                select(Shop).where(Shop.organization_id == organization_id).order_by(Shop.id.asc())
            )
        ).all()
    )
    memberships = list(
        (
            await session.scalars(
                select(Membership).where(Membership.organization_id == organization_id)
            )
        ).all()
    )
    org_wide_users = {m.user_id for m in memberships if m.shop_id is None}
    shop_users: dict[int, set[int]] = defaultdict(set)
    for m in memberships:
        if m.shop_id is not None:
            shop_users[m.shop_id].add(m.user_id)

    sku_rows = (
        await session.execute(
            select(Sku.shop_id, func.count(Sku.id))
            .where(Sku.shop_id.in_([s.id for s in shops] or [-1]))
            .group_by(Sku.shop_id)
        )
    ).all()
    sku_counts: dict[int, int] = {int(shop_id): int(cnt) for shop_id, cnt in sku_rows}
    items = [
        OrgShopOverviewItem(
            id=shop.id,
            shop_code=f"SHOP-{shop.id:03d}",
            name=shop.name,
            platform=shop.platform,
            timezone=shop.timezone,
            status=shop.status,
            member_count=len(org_wide_users | shop_users.get(shop.id, set())),
            sku_count=int(sku_counts.get(shop.id, 0)),
        )
        for shop in shops
    ]
    return OrgShopListResponse(
        organization_id=organization_id,
        organization_code=f"ORG-{organization_id:03d}",
        organization_name=org_name,
        organization_status=org.status if org else "active",
        items=items,
    )


async def create_org_member(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    payload: OrgMemberCreateRequest,
) -> OrgMemberItem:
    existing = await session.scalar(select(User.id).where(User.username == payload.username))
    if existing is not None:
        raise AppError(
            409,
            "USERNAME_ALREADY_EXISTS",
            f"账号 {payload.username} 已存在，请更换用户名。",
            detail="Username already exists",
        )

    target_shop_ids: list[int | None]
    if payload.scope_type == "org":
        target_shop_ids = [None]
    else:
        validated = await _validate_shop_ids(
            session, organization_id=org_admin.organization_id, shop_ids=payload.shop_ids
        )
        target_shop_ids = cast(list[int | None], validated)

    password_hash = await run_in_threadpool(PASSWORD_HASHER.hash, payload.password)
    user = User(
        username=payload.username,
        name=payload.name,
        status="active",
        password_hash=password_hash,
    )
    session.add(user)
    await session.flush()

    for sid in target_shop_ids:
        session.add(
            Membership(
                user_id=user.id,
                organization_id=org_admin.organization_id,
                shop_id=sid,
                role=payload.role,
            )
        )
    await session.flush()

    await write_audit_log(
        session,
        organization_id=org_admin.organization_id,
        shop_id=org_admin.default_shop_id,
        actor_id=org_admin.user_id,
        action="permission.member.created",
        resource_type="user",
        resource_id=user.id,
        after_json={
            "username": user.username,
            "name": user.name,
            "role": payload.role.value,
            "scope_type": payload.scope_type,
            "shop_ids": [sid for sid in target_shop_ids if sid is not None],
        },
        metadata_json={"scope": "organization"},
    )
    await session.flush()

    shop_rows = (
        await session.execute(
            select(Shop.id, Shop.name).where(Shop.organization_id == org_admin.organization_id)
        )
    ).all()
    return await _load_member_item(
        session,
        organization_id=org_admin.organization_id,
        user=user,
        shop_names={sid: sname for sid, sname in shop_rows},
    )


async def update_org_member(
    session: AsyncSession,
    *,
    org_admin: OrgAdminContext,
    user_id: int,
    payload: OrgMemberUpdateRequest,
) -> OrgMemberItem:
    user = await session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise AppError(404, "USER_NOT_FOUND", "未找到该组织成员。", detail="User not found")

    current_memberships = list(
        (
            await session.scalars(
                select(Membership)
                .where(
                    Membership.organization_id == org_admin.organization_id,
                    Membership.user_id == user_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if not current_memberships:
        raise AppError(404, "MEMBER_NOT_FOUND", "当前组织下无此成员授权记录。", detail="Member not found")

    before_role = _pick_primary_role([m.role for m in current_memberships])
    before_scope_type: Literal["org", "shops"] = (
        "org" if any(m.shop_id is None for m in current_memberships) else "shops"
    )
    before_shop_ids = sorted({m.shop_id for m in current_memberships if m.shop_id is not None})
    before_state = {
        "name": user.name,
        "status": user.status,
        "role": before_role.value,
        "scope_type": before_scope_type,
        "shop_ids": before_shop_ids,
    }

    next_status = payload.status or user.status
    next_role = payload.role or before_role
    next_scope_type = payload.scope_type or before_scope_type
    if next_scope_type == "org":
        next_shop_ids: list[int | None] = [None]
    else:
        raw_shop_ids = payload.shop_ids if payload.shop_ids is not None else before_shop_ids
        validated = await _validate_shop_ids(
            session, organization_id=org_admin.organization_id, shop_ids=raw_shop_ids
        )
        next_shop_ids = cast(list[int | None], validated)

    # 核心防护：禁止停用、降权或收窄最后一名启用状态的组织级管理员
    was_active_org_admin = (
        user.status == "active"
        and any(m.role == Role.ADMIN and m.shop_id is None for m in current_memberships)
    )
    will_be_active_org_admin = (
        next_status == "active"
        and next_role == Role.ADMIN
        and next_scope_type == "org"
    )
    if was_active_org_admin and not will_be_active_org_admin:
        other_active_admins = (
            await session.scalar(
                select(func.count(func.distinct(Membership.user_id)))
                .join(User, User.id == Membership.user_id)
                .where(
                    Membership.organization_id == org_admin.organization_id,
                    Membership.shop_id.is_(None),
                    Membership.role == Role.ADMIN,
                    Membership.user_id != user_id,
                    User.status == "active",
                )
            )
        ) or 0
        if other_active_admins == 0:
            raise AppError(
                409,
                "LAST_ORG_ADMIN_PROTECTED",
                "组织内至少保留一名启用状态的组织管理员。",
                detail="Cannot disable or downgrade the last active organization admin",
            )

    if payload.name is not None:
        user.name = payload.name
    user.status = next_status

    await session.execute(
        delete(Membership).where(
            Membership.organization_id == org_admin.organization_id,
            Membership.user_id == user_id,
        )
    )
    for sid in next_shop_ids:
        session.add(
            Membership(
                user_id=user.id,
                organization_id=org_admin.organization_id,
                shop_id=sid,
                role=next_role,
            )
        )
    await session.flush()

    after_state = {
        "name": user.name,
        "status": user.status,
        "role": next_role.value,
        "scope_type": next_scope_type,
        "shop_ids": [sid for sid in next_shop_ids if sid is not None],
    }
    audit_entry = await write_audit_log(
        session,
        organization_id=org_admin.organization_id,
        shop_id=org_admin.default_shop_id,
        actor_id=org_admin.user_id,
        action="permission.member.updated",
        resource_type="user",
        resource_id=user.id,
        before_json=before_state,
        after_json=after_state,
        metadata_json={"scope": "organization"},
    )
    await session.flush()

    shop_rows = (
        await session.execute(
            select(Shop.id, Shop.name).where(Shop.organization_id == org_admin.organization_id)
        )
    ).all()
    shop_names = {sid: sname for sid, sname in shop_rows}
    updated_item = await _load_member_item(
        session,
        organization_id=org_admin.organization_id,
        user=user,
        shop_names=shop_names,
    )
    before_scope_str = (
        "组织级·全部店铺"
        if before_scope_type == "org"
        else ("、".join(shop_names.get(sid, f"店铺 #{sid}") for sid in before_shop_ids) or "未授权店铺")
    )
    after_scope_str = updated_item.scope_summary
    updated_item.last_audit_id = audit_entry.id
    updated_item.last_change_before = f"{before_scope_str} · {ROLE_METADATA[before_role][0]}"
    updated_item.last_change_after = f"{after_scope_str} · {ROLE_METADATA[next_role][0]}"
    return updated_item
