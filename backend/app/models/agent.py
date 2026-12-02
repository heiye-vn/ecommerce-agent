from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (
        Index("ix_agent_sessions_user_shop", "user_id", "shop_id"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(String(200))
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_agent_messages_role"),
        Index("ix_agent_messages_session_created", "session_id", "created_at"),
    )

    session_id: Mapped[int] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text())
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class AgentTask(Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (
        Index("ix_agent_tasks_session_created", "session_id", "created_at"),
        Index("ix_agent_tasks_trace_id", "trace_id"),
    )

    session_id: Mapped[int] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    task_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(32))
    llm_provider: Mapped[str | None] = mapped_column(String(32))
    model_name: Mapped[str | None] = mapped_column(String(120))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    input_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class AgentToolCall(Base):
    __tablename__ = "agent_tool_calls"
    __table_args__ = (
        CheckConstraint("status IN ('succeeded', 'failed')", name="ck_agent_tool_calls_status"),
        Index("ix_agent_tool_calls_task_id", "task_id"),
    )

    task_id: Mapped[int] = mapped_column(ForeignKey("agent_tasks.id", ondelete="CASCADE"))
    tool_name: Mapped[str] = mapped_column(String(64))
    request_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    response_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text())
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class LangGraphCheckpoint(Base):
    __tablename__ = "langgraph_checkpoints"
    __table_args__ = (
        UniqueConstraint("thread_id", "checkpoint_ns", "checkpoint_id", name="uq_lg_checkpoints_thread_ns_id"),
        Index("ix_lg_checkpoints_thread_ns_created", "thread_id", "checkpoint_ns", "created_at"),
    )

    thread_id: Mapped[str] = mapped_column(String(160))
    checkpoint_ns: Mapped[str] = mapped_column(String(160), server_default="")
    checkpoint_id: Mapped[str] = mapped_column(String(160))
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(160))
    checkpoint_type: Mapped[str] = mapped_column(String(64))
    checkpoint_blob: Mapped[bytes] = mapped_column(LargeBinary)
    metadata_type: Mapped[str] = mapped_column(String(64))
    metadata_blob: Mapped[bytes] = mapped_column(LargeBinary)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class LangGraphCheckpointWrite(Base):
    __tablename__ = "langgraph_checkpoint_writes"
    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_lg_writes_key",
        ),
        Index("ix_lg_writes_thread_ns_checkpoint", "thread_id", "checkpoint_ns", "checkpoint_id"),
    )

    thread_id: Mapped[str] = mapped_column(String(160))
    checkpoint_ns: Mapped[str] = mapped_column(String(160), server_default="")
    checkpoint_id: Mapped[str] = mapped_column(String(160))
    task_id: Mapped[str] = mapped_column(String(160))
    task_path: Mapped[str] = mapped_column(String(256), server_default="")
    idx: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String(160))
    value_type: Mapped[str] = mapped_column(String(64))
    value_blob: Mapped[bytes] = mapped_column(LargeBinary)


class AgentApprovalWorkflow(Base):
    __tablename__ = "agent_approval_workflows"
    __table_args__ = (
        CheckConstraint(
            "status IN ('interrupted', 'resumed_approved', 'resumed_rejected', 'cancelled')",
            name="ck_agent_approval_workflows_status",
        ),
        Index("ix_agent_approval_workflows_session", "session_id", "created_at"),
        Index("ix_agent_approval_workflows_shop_status", "shop_id", "status"),
    )

    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"))
    session_id: Mapped[int] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    approval_id: Mapped[int] = mapped_column(ForeignKey("approvals.id", ondelete="CASCADE"), unique=True)
    approval_no: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(32))
    thread_id: Mapped[str] = mapped_column(String(160), unique=True)
    status: Mapped[str] = mapped_column(String(32))
    interrupt_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resume_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resumed_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_messages.id", ondelete="SET NULL")
    )
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
