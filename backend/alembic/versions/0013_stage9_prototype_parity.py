"""Add sku spec column, promotion draft status, and inventory notification category."""

import sqlalchemy as sa
from alembic import op

revision = "0013_stage9_prototype_parity"
down_revision = "0012_langgraph_checkpoints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("skus", sa.Column("spec", sa.String(length=120), nullable=True))

    op.drop_constraint("ck_promotions_status", "promotions", type_="check")
    op.create_check_constraint(
        "ck_promotions_status",
        "promotions",
        "status IN ('draft', 'pending_approval', 'approved', 'scheduled', 'active', "
        "'completed', 'rejected', 'cancelled', 'failed')",
    )

    op.drop_constraint("ck_notifications_category", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_category",
        "notifications",
        "category IN ('approval', 'promotion', 'job', 'refund', 'price_change', 'inventory')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE category = 'inventory'")
    op.drop_constraint("ck_notifications_category", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_category",
        "notifications",
        "category IN ('approval', 'promotion', 'job', 'refund', 'price_change')",
    )

    op.execute("DELETE FROM promotions WHERE status = 'draft'")
    op.drop_constraint("ck_promotions_status", "promotions", type_="check")
    op.create_check_constraint(
        "ck_promotions_status",
        "promotions",
        "status IN ('pending_approval', 'approved', 'scheduled', 'active', "
        "'completed', 'rejected', 'cancelled', 'failed')",
    )

    op.drop_column("skus", "spec")
