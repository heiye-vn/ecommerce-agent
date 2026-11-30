"""Add trace_id observability columns and sandbox runtime/fault tables."""

import sqlalchemy as sa
from alembic import op

revision = "0011_stage6_sandbox_trace"
down_revision = "0010_knowledge_base_pgvector"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_tasks", sa.Column("trace_id", sa.String(64), nullable=True))
    op.create_index("ix_agent_tasks_trace_id", "agent_tasks", ["trace_id"])

    op.add_column("audit_logs", sa.Column("trace_id", sa.String(64), nullable=True))
    op.create_index("ix_audit_logs_trace_id", "audit_logs", ["trace_id"])

    op.add_column("jobs", sa.Column("trace_id", sa.String(64), nullable=True))
    op.create_index("ix_jobs_trace_id", "jobs", ["trace_id"])

    op.create_table(
        "sandbox_runtime_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("env_key", sa.String(32), server_default="default", nullable=False),
        sa.Column("business_date", sa.Date(), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("env_key", name="uq_sandbox_runtime_state_env_key"),
    )

    op.create_table(
        "sandbox_fault_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("shop_id", sa.Integer(), nullable=True),
        sa.Column("scenario", sa.String(48), nullable=False),
        sa.Column("target_job_no", sa.String(32), nullable=True),
        sa.Column("target_resource_type", sa.String(40), nullable=True),
        sa.Column("remaining_hits", sa.Integer(), server_default="1", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "shop_id"],
            ["shops.organization_id", "shops.id"],
            name="fk_sandbox_fault_rules_shop_organization",
        ),
        sa.CheckConstraint(
            "scenario IN ('worker_transient_error', 'worker_non_retryable_error', 'rerank_timeout')",
            name="ck_sandbox_fault_rules_scenario",
        ),
        sa.CheckConstraint("remaining_hits >= -1", name="ck_sandbox_fault_rules_hits"),
    )
    op.create_index(
        "ix_sandbox_fault_rules_org_enabled",
        "sandbox_fault_rules",
        ["organization_id", "enabled", "scenario"],
    )


def downgrade() -> None:
    op.drop_index("ix_sandbox_fault_rules_org_enabled", table_name="sandbox_fault_rules")
    op.drop_table("sandbox_fault_rules")
    op.drop_table("sandbox_runtime_state")

    op.drop_index("ix_jobs_trace_id", table_name="jobs")
    op.drop_column("jobs", "trace_id")

    op.drop_index("ix_audit_logs_trace_id", table_name="audit_logs")
    op.drop_column("audit_logs", "trace_id")

    op.drop_index("ix_agent_tasks_trace_id", table_name="agent_tasks")
    op.drop_column("agent_tasks", "trace_id")
