from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Approval, Job, Order, Product, Promotion, Sku
from app.schemas.search import WorkspaceSearchItem, WorkspaceSearchResponse


async def search_workspace_entities(
    session: AsyncSession,
    *,
    shop_id: int,
    keyword: str,
    limit: int = 20,
) -> WorkspaceSearchResponse:
    """在当前授权店铺内聚合检索 SKU、订单、促销、审批与后台任务。"""
    cleaned = keyword.strip()
    if not cleaned:
        return WorkspaceSearchResponse(query="", items=[])

    pattern = f"%{cleaned}%"
    per_kind_limit = max(3, min(8, limit // 2))
    items: list[WorkspaceSearchItem] = []

    sku_rows = (
        await session.execute(
            select(Sku.id, Sku.sku_code, Sku.status, Sku.current_price, Product.name, Product.category)
            .join(Product, and_(Product.shop_id == Sku.shop_id, Product.id == Sku.product_id))
            .where(
                Sku.shop_id == shop_id,
                or_(
                    Sku.sku_code.ilike(pattern),
                    Product.name.ilike(pattern),
                    Product.category.ilike(pattern),
                ),
            )
            .order_by(Sku.sku_code.asc())
            .limit(per_kind_limit)
        )
    ).all()
    for sku_id, sku_code, status, price, product_name, category in sku_rows:
        items.append(
            WorkspaceSearchItem(
                kind="sku",
                id=sku_id,
                code=sku_code,
                title=f"{product_name}（{sku_code}）",
                subtitle=f"{category} · ¥{price:.2f}",
                status=status,
                path=f"/catalog/{sku_id}",
            )
        )

    order_rows = (
        await session.scalars(
            select(Order)
            .where(Order.shop_id == shop_id, Order.order_no.ilike(pattern))
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(per_kind_limit)
        )
    ).all()
    for order in order_rows:
        items.append(
            WorkspaceSearchItem(
                kind="order",
                id=order.id,
                code=order.order_no,
                title=f"订单 {order.order_no}",
                subtitle=f"实付 ¥{order.paid_amount:.2f}",
                status=order.status,
                path=f"/orders/{order.id}",
            )
        )

    promo_rows = (
        await session.scalars(
            select(Promotion)
            .where(
                Promotion.shop_id == shop_id,
                or_(Promotion.promotion_no.ilike(pattern), Promotion.name.ilike(pattern)),
            )
            .order_by(Promotion.created_at.desc(), Promotion.id.desc())
            .limit(per_kind_limit)
        )
    ).all()
    for promo in promo_rows:
        items.append(
            WorkspaceSearchItem(
                kind="promotion",
                id=promo.id,
                code=promo.promotion_no,
                title=f"{promo.name}（{promo.promotion_no}）",
                subtitle=f"版本 V{promo.version}",
                status=promo.status,
                path=f"/promotions/{promo.id}",
            )
        )

    approval_rows = (
        await session.scalars(
            select(Approval)
            .where(Approval.shop_id == shop_id, Approval.approval_no.ilike(pattern))
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(per_kind_limit)
        )
    ).all()
    for approval in approval_rows:
        items.append(
            WorkspaceSearchItem(
                kind="approval",
                id=approval.id,
                code=approval.approval_no,
                title=f"审批单 {approval.approval_no}",
                subtitle=f"{approval.action_type} · V{approval.resource_version}",
                status=approval.status,
                path=f"/approvals/{approval.id}",
            )
        )

    job_rows = (
        await session.scalars(
            select(Job)
            .where(Job.shop_id == shop_id, Job.job_no.ilike(pattern))
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(per_kind_limit)
        )
    ).all()
    for job in job_rows:
        items.append(
            WorkspaceSearchItem(
                kind="job",
                id=job.id,
                code=job.job_no,
                title=f"任务 {job.job_no}",
                subtitle=f"{job.job_type} · {job.resource_type}#{job.resource_id}",
                status=job.status,
                path=f"/tasks/{job.id}",
            )
        )

    return WorkspaceSearchResponse(query=cleaned, items=items[:limit])