"""Add LangGraph checkpoints and agent approval HITL workflow tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0012_langgraph_checkpoints"
down_revision = "0011_stage6_sandbox_trace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "langgraph_checkpoints",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("thread_id", sa.String(160), nullable=False),
        sa.Column("checkpoint_ns", sa.String(160), server_default="", nullable=False),
        sa.Column("checkpoint_id", sa.String(160), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(160), nullable=True),
        sa.Column("checkpoint_type", sa.String(64), nullable=False),
        sa.Column("checkpoint_blob", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_type", sa.String(64), nullable=False),
        sa.Column("metadata_blob", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.UniqueConstraint("thread_id", "checkpoint_ns", "checkpoint_id", name="uq_lg_checkpoints_thread_ns_id"),
    )
    op.create_index(
        "ix_lg_checkpoints_thread_ns_created",
        "langgraph_checkpoints",
        ["thread_id", "checkpoint_ns", "created_at"],
    )

    op.create_table(
        "langgraph_checkpoint_writes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("thread_id", sa.String(160), nullable=False),
        sa.Column("checkpoint_ns", sa.String(160), server_default="", nullable=False),
        sa.Column("checkpoint_id", sa.String(160), nullable=False),
        sa.Column("task_id", sa.String(160), nullable=False),
        sa.Column("task_path", sa.String(256), server_default="", nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(160), nullable=False),
        sa.Column("value_type", sa.String(64), nullable=False),
        sa.Column("value_blob", sa.LargeBinary(), nullable=False),
        sa.UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_lg_writes_key",
        ),
    )
    op.create_index(
        "ix_lg_writes_thread_ns_checkpoint",
        "langgraph_checkpoint_writes",
        ["thread_id", "checkpoint_ns", "checkpoint_id"],
    )

    op.create_table(
        "agent_approval_workflows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("shop_id", sa.Integer(), sa.ForeignKey("shops.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("approval_id", sa.Integer(), sa.ForeignKey("approvals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("approval_no", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(32), nullable=False),
        sa.Column("thread_id", sa.String(160), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("interrupt_payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("resume_payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "resumed_message_id",
            sa.Integer(),
            sa.ForeignKey("agent_messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("approval_id"),
        sa.UniqueConstraint("thread_id"),
        sa.CheckConstraint(
            "status IN ('interrupted', 'resumed_approved', 'resumed_rejected', 'cancelled')",
            name="ck_agent_approval_workflows_status",
        ),
    )
    op.create_index(
        "ix_agent_approval_workflows_session",
        "agent_approval_workflows",
        ["session_id", "created_at"],
    )
    op.create_index(
        "ix_agent_approval_workflows_shop_status",
        "agent_approval_workflows",
        ["shop_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_approval_workflows_shop_status", table_name="agent_approval_workflows")
    op.drop_index("ix_agent_approval_workflows_session", table_name="agent_approval_workflows")
    op.drop_table("agent_approval_workflows")

    op.drop_index("ix_lg_writes_thread_ns_checkpoint", table_name="langgraph_checkpoint_writes")
    op.drop_table("langgraph_checkpoint_writes")

    op.drop_index("ix_lg_checkpoints_thread_ns_created", table_name="langgraph_checkpoints")
    op.drop_table("langgraph_checkpoints")
