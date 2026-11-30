from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.security import PASSWORD_HASHER
from app.models import Membership, Organization, Role, SandboxRuntimeState, User
from app.services.seed import DEMO_ORGANIZATION

ADMIN_USERNAME = "admin.demo"
ADMIN_DISPLAY_NAME = "陈管理员"


async def seed_stage6_sandbox(session: AsyncSession, admin_password: str) -> dict[str, bool]:
    """
    为本地沙箱幂等初始化组织级管理员 `admin.demo` 及沙箱运行态记录。
    组织级管理员持有 `Membership(shop_id=None, role=Role.ADMIN)`，可管理全部店铺权限与沙箱故障注入。
    """
    await session.execute(text("SELECT pg_advisory_xact_lock(726006)"))
    org = await session.scalar(
        select(Organization).where(Organization.name == DEMO_ORGANIZATION, Organization.status == "active")
    )
    if org is None:
        raise ValueError("Demo organization not found; run python -m scripts.seed first")

    created = {"admin": False, "runtime_state": False}

    admin = await session.scalar(select(User).where(User.username == ADMIN_USERNAME))
    if admin is None:
        admin = User(
            username=ADMIN_USERNAME,
            name=ADMIN_DISPLAY_NAME,
            status="active",
            password_hash=await run_in_threadpool(PASSWORD_HASHER.hash, admin_password),
        )
        session.add(admin)
        await session.flush()
        created["admin"] = True

    existing_membership = await session.scalar(
        select(Membership).where(
            Membership.user_id == admin.id,
            Membership.organization_id == org.id,
            Membership.shop_id.is_(None),
            Membership.role == Role.ADMIN,
        )
    )
    if existing_membership is None:
        session.add(
            Membership(
                user_id=admin.id,
                organization_id=org.id,
                shop_id=None,
                role=Role.ADMIN,
            )
        )
        created["admin"] = True

    runtime_state = await session.scalar(
        select(SandboxRuntimeState).where(SandboxRuntimeState.env_key == "default")
    )
    if runtime_state is None:
        session.add(SandboxRuntimeState(env_key="default", business_date=None, updated_by=admin.id))
        created["runtime_state"] = True

    await session.flush()
    return created
