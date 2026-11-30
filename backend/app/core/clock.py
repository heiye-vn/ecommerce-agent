from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEFAULT_SANDBOX_BUSINESS_DATE
from app.models.sandbox import SandboxRuntimeState

DEFAULT_SHOP_TIMEZONE = "Asia/Shanghai"


@dataclass(frozen=True)
class BusinessClock:
    """统一业务时钟，支持数据库沙箱运行态覆盖、环境固定业务日或真实系统时间。"""

    sandbox_business_date: date | None = DEFAULT_SANDBOX_BUSINESS_DATE

    def business_date(self, timezone_name: str = DEFAULT_SHOP_TIMEZONE) -> date:
        if self.sandbox_business_date is not None:
            return self.sandbox_business_date
        return datetime.now(ZoneInfo(timezone_name)).date()

    def now(self, timezone_name: str = DEFAULT_SHOP_TIMEZONE) -> datetime:
        tz = ZoneInfo(timezone_name)
        if self.sandbox_business_date is not None:
            return datetime.combine(self.sandbox_business_date, time.min, tz)
        return datetime.now(tz)

    async def resolve_business_date(
        self, session: AsyncSession, timezone_name: str = DEFAULT_SHOP_TIMEZONE
    ) -> date:
        override = await session.scalar(
            select(SandboxRuntimeState.business_date).where(SandboxRuntimeState.env_key == "default")
        )
        if override is not None:
            return override
        return self.business_date(timezone_name)

    async def resolve_now(
        self, session: AsyncSession, timezone_name: str = DEFAULT_SHOP_TIMEZONE
    ) -> datetime:
        override = await session.scalar(
            select(SandboxRuntimeState.business_date).where(SandboxRuntimeState.env_key == "default")
        )
        if override is not None:
            return datetime.combine(override, time.min, ZoneInfo(timezone_name))
        return self.now(timezone_name)
