from datetime import UTC, date, datetime
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.clock import BusinessClock
from app.core.security import (
    REFRESH_LIFETIME,
    AuthSettings,
    issue_access_token,
    read_access_token,
    verify_password,
)
from app.models import Approval, AuthSession, Membership, Notification, Organization, Role, Shop, User
from app.schemas.auth import LoginRequest, LoginResponse, OrgAdminContext, ShopAccess, UserInfo


def hash_refresh_token(token: str) -> str:
    return sha256(token.encode()).hexdigest()


async def accessible_shops(
    session: AsyncSession, user_id: int, shop_id: int | None = None
) -> list[ShopAccess]:
    query = (
        select(Shop.id, Shop.organization_id, Shop.name, Shop.timezone, Membership.role)
        .join(Organization, Shop.organization_id == Organization.id)
        .join(
            Membership,
            and_(
                Membership.organization_id == Shop.organization_id,
                or_(Membership.shop_id.is_(None), Membership.shop_id == Shop.id),
            ),
        )
        .where(Membership.user_id == user_id, Organization.status == "active", Shop.status == "active")
        .order_by(Shop.id, Membership.role)
    )
    if shop_id is not None:
        query = query.where(Shop.id == shop_id)
    shops: dict[int, ShopAccess] = {}
    for shop_key, organization_id, name, timezone, role in (await session.execute(query)):
        if shop_key not in shops:
            shops[shop_key] = ShopAccess(
                id=shop_key, organization_id=organization_id, name=name, timezone=timezone, roles=[]
            )
        if role not in shops[shop_key].roles:
            shops[shop_key].roles.append(role)
    shop_list = list(shops.values())
    if shop_list:
        shop_ids = [s.id for s in shop_list]
        unread_rows = (
            await session.execute(
                select(Notification.shop_id, func.count(Notification.id))
                .where(
                    Notification.shop_id.in_(shop_ids),
                    Notification.user_id == user_id,
                    Notification.is_read.is_(False),
                )
                .group_by(Notification.shop_id)
            )
        ).all()
        unread_map = {int(sid): int(cnt) for sid, cnt in unread_rows}
        approver_shop_ids = [s.id for s in shop_list if Role.APPROVER in s.roles]
        pending_map: dict[int, int] = {}
        if approver_shop_ids:
            pending_rows = (
                await session.execute(
                    select(Approval.shop_id, func.count(Approval.id))
                    .where(
                        Approval.shop_id.in_(approver_shop_ids),
                        Approval.status == "pending",
                        Approval.requester_id != user_id,
                    )
                    .group_by(Approval.shop_id)
                )
            ).all()
            pending_map = {int(sid): int(cnt) for sid, cnt in pending_rows}
        for s in shop_list:
            s.unread_notifications = unread_map.get(s.id, 0)
            s.pending_approvals = pending_map.get(s.id, 0)
    return shop_list


async def is_organization_admin(session: AsyncSession, user_id: int) -> bool:
    matched = await session.scalar(
        select(Membership.id)
        .join(Organization, Membership.organization_id == Organization.id)
        .where(
            Membership.user_id == user_id,
            Membership.shop_id.is_(None),
            Membership.role == Role.ADMIN,
            Organization.status == "active",
        )
        .limit(1)
    )
    return matched is not None


async def get_org_admin_context(session: AsyncSession, user_id: int) -> OrgAdminContext | None:
    row = (
        await session.execute(
            select(
                User.id,
                User.name,
                Organization.id,
                Organization.name,
            )
            .join(Membership, Membership.user_id == User.id)
            .join(Organization, Membership.organization_id == Organization.id)
            .where(
                User.id == user_id,
                User.status == "active",
                Organization.status == "active",
                Membership.shop_id.is_(None),
                Membership.role == Role.ADMIN,
            )
            .order_by(Organization.id.asc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    uid, user_name, org_id, org_name = row
    default_shop_id = await session.scalar(
        select(Shop.id)
        .where(Shop.organization_id == org_id, Shop.status == "active")
        .order_by(Shop.id.asc())
        .limit(1)
    )
    if default_shop_id is None:
        return None
    return OrgAdminContext(
        user_id=uid,
        organization_id=org_id,
        organization_name=org_name,
        default_shop_id=default_shop_id,
        user_name=user_name,
    )


def login_response(
    settings: AuthSettings,
    user: User,
    auth_session: AuthSession,
    shops: list[ShopAccess],
    *,
    is_org_admin: bool = False,
    sandbox_mode: bool = True,
    business_date: date | None = None,
) -> LoginResponse:
    assert user.username is not None
    return LoginResponse(
        access_token=issue_access_token(settings, user.id, auth_session.id),
        user=UserInfo(id=user.id, username=user.username, name=user.name),
        shops=shops,
        is_org_admin=is_org_admin,
        sandbox_mode=sandbox_mode,
        business_date=business_date,
    )


async def login(
    session: AsyncSession,
    settings: AuthSettings,
    credentials: LoginRequest,
    *,
    sandbox_mode: bool = True,
    clock: BusinessClock | None = None,
) -> tuple[LoginResponse, str, datetime] | None:
    user = await session.scalar(select(User).where(User.username == credentials.username.strip()))
    matches = await run_in_threadpool(
        verify_password, credentials.password, user.password_hash if user else None
    )
    if not matches or user is None or user.status != "active":
        return None
    shops = await accessible_shops(session, user.id)
    if not shops:
        return None
    is_admin = await is_organization_admin(session, user.id)
    resolved_date = await (clock or BusinessClock()).resolve_business_date(session, shops[0].timezone)
    await session.execute(
        delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at <= func.now())
    )
    token = token_urlsafe(32)
    auth_session = AuthSession(
        user_id=user.id, refresh_hash=hash_refresh_token(token),
        expires_at=datetime.now(UTC) + REFRESH_LIFETIME,
    )
    session.add(auth_session)
    await session.flush()
    return (
        login_response(
            settings,
            user,
            auth_session,
            shops,
            is_org_admin=is_admin,
            sandbox_mode=sandbox_mode,
            business_date=resolved_date,
        ),
        token,
        auth_session.expires_at,
    )


async def refresh(
    session: AsyncSession,
    settings: AuthSettings,
    token: str,
    *,
    sandbox_mode: bool = True,
    clock: BusinessClock | None = None,
) -> tuple[LoginResponse, str, datetime] | None:
    result = await session.execute(
        select(AuthSession, User)
        .join(User, AuthSession.user_id == User.id)
        .where(
            AuthSession.refresh_hash == hash_refresh_token(token), AuthSession.expires_at > func.now(),
            User.status == "active", User.username.is_not(None),
        )
        .with_for_update(of=AuthSession)
    )
    pair = result.one_or_none()
    if pair is None:
        return None
    auth_session, user = pair
    shops = await accessible_shops(session, user.id)
    if not shops:
        return None
    is_admin = await is_organization_admin(session, user.id)
    resolved_date = await (clock or BusinessClock()).resolve_business_date(session, shops[0].timezone)
    token = token_urlsafe(32)
    auth_session.refresh_hash = hash_refresh_token(token)
    return (
        login_response(
            settings,
            user,
            auth_session,
            shops,
            is_org_admin=is_admin,
            sandbox_mode=sandbox_mode,
            business_date=resolved_date,
        ),
        token,
        auth_session.expires_at,
    )


async def logout(
    session: AsyncSession, settings: AuthSettings, refresh_token: str | None, access_token: str | None
) -> None:
    conditions = []
    if refresh_token:
        conditions.append(AuthSession.refresh_hash == hash_refresh_token(refresh_token))
    claims = read_access_token(settings, access_token) if access_token else None
    if claims:
        user_id, session_id = claims
        conditions.append(and_(AuthSession.id == session_id, AuthSession.user_id == user_id))
    if conditions:
        await session.execute(delete(AuthSession).where(or_(*conditions)))


async def authenticated_user(session: AsyncSession, settings: AuthSettings, token: str) -> int | None:
    claims = read_access_token(settings, token)
    if claims is None:
        return None
    user_id, session_id = claims
    return await session.scalar(
        select(AuthSession.user_id)
        .join(User, AuthSession.user_id == User.id)
        .where(
            AuthSession.id == session_id, AuthSession.user_id == user_id,
            AuthSession.expires_at > func.now(), User.status == "active", User.username.is_not(None),
        )
    )
