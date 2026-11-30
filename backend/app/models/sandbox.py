from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SandboxRuntimeState(Base):
    """本地沙箱运行态（动态业务日期等跨进程共享事实源）。"""

    __tablename__ = "sandbox_runtime_state"
    __table_args__ = (
        UniqueConstraint("env_key", name="uq_sandbox_runtime_state_env_key"),
    )

    env_key: Mapped[str] = mapped_column(String(32), server_default="default")
    business_date: Mapped[date | None] = mapped_column(Date)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SandboxFaultRule(Base):
    """本地沙箱持久化故障注入规则，跨 API / Worker / RAG 进程生效。"""

    __tablename__ = "sandbox_fault_rules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shop_id"],
            ["shops.organization_id", "shops.id"],
            name="fk_sandbox_fault_rules_shop_organization",
        ),
        CheckConstraint(
            "scenario IN ('worker_transient_error', 'worker_non_retryable_error', 'rerank_timeout')",
            name="ck_sandbox_fault_rules_scenario",
        ),
        CheckConstraint("remaining_hits >= -1", name="ck_sandbox_fault_rules_hits"),
        Index("ix_sandbox_fault_rules_org_enabled", "organization_id", "enabled", "scenario"),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    shop_id: Mapped[int | None]
    scenario: Mapped[str] = mapped_column(String(48))
    target_job_no: Mapped[str | None] = mapped_column(String(32))
    target_resource_type: Mapped[str | None] = mapped_column(String(40))
    remaining_hits: Mapped[int] = mapped_column(Integer, server_default="1")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
