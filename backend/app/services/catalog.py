import math
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Inventory, Order, OrderItem, Product, Shop, Sku
from app.schemas.catalog import (
    CatalogHealthIssue,
    CatalogHealthResponse,
    CatalogSku,
    ReplenishmentSuggestionItem,
)
from app.services.inventory import LOW_STOCK_THRESHOLD
from app.services.orders import PAID_ORDER_STATUSES

LOW_MARGIN_THRESHOLD = Decimal("0.15")


async def list_skus(session: AsyncSession, shop_id: int) -> list[CatalogSku]:
    query = (
        select(
            Sku.sku_code, Product.name.label("product_name"), Product.category,
            case((Product.status != "active", Product.status), else_=Sku.status).label("status"),
            Sku.current_price, Inventory.available_qty, Inventory.reserved_qty,
        )
        .join(Product, and_(Sku.shop_id == Product.shop_id, Sku.product_id == Product.id))
        .outerjoin(Inventory, Inventory.sku_id == Sku.id)
        .where(Sku.shop_id == shop_id)
        .order_by(Sku.sku_code)
    )
    return [CatalogSku.model_validate(row) for row in (await session.execute(query)).mappings()]


async def get_catalog_health_and_replenishment(
    session: AsyncSession,
    *,
    shop_id: int,
    as_of: date,
    days: int = 7,
    safety_days: int = 14,
) -> CatalogHealthResponse:
    """检查商品资料完整性、毛利健康度，并基于近 N 日销量与安全库存计算补货建议。"""
    shop_row = (await session.execute(select(Shop.name, Shop.timezone).where(Shop.id == shop_id))).one_or_none()
    if shop_row is None:
        raise AppError(404, "SHOP_NOT_FOUND", "当前店铺不存在。", detail="Shop not found")
    shop_name, tz_name = shop_row
    shop_tz = ZoneInfo(tz_name)
    start_date = as_of - timedelta(days=days)
    win_start = datetime.combine(start_date, time.min, shop_tz)
    win_end = datetime.combine(as_of, time.min, shop_tz)

    sales_rows = (
        await session.execute(
            select(
                OrderItem.sku_id,
                func.coalesce(func.sum(OrderItem.quantity), 0).label("units"),
            )
            .join(Order, and_(Order.id == OrderItem.order_id, Order.shop_id == OrderItem.shop_id))
            .where(
                OrderItem.shop_id == shop_id,
                Order.status.in_(PAID_ORDER_STATUSES),
                Order.paid_at >= win_start,
                Order.paid_at < win_end,
            )
            .group_by(OrderItem.sku_id)
        )
    ).all()
    units_by_sku: dict[int, int] = {int(sku_id): int(units or 0) for sku_id, units in sales_rows}

    sku_rows = (
        await session.execute(
            select(
                Sku.id,
                Sku.sku_code,
                Product.name.label("product_name"),
                Product.category,
                case((Product.status != "active", Product.status), else_=Sku.status).label("effective_status"),
                Sku.current_price,
                Sku.cost,
                Inventory.available_qty,
                Inventory.reserved_qty,
            )
            .join(Product, and_(Sku.shop_id == Product.shop_id, Sku.product_id == Product.id))
            .outerjoin(Inventory, Inventory.sku_id == Sku.id)
            .where(Sku.shop_id == shop_id)
            .order_by(Sku.sku_code.asc())
        )
    ).mappings().all()

    issues: list[CatalogHealthIssue] = []
    replenishments: list[ReplenishmentSuggestionItem] = []
    active_skus = 0

    for row in sku_rows:
        sku_id = int(row["id"])
        sku_code = str(row["sku_code"])
        product_name = str(row["product_name"] or "")
        category = str(row["category"] or "")
        status = str(row["effective_status"])
        current_price = Decimal(row["current_price"]).quantize(Decimal("0.01"))
        cost_price = Decimal(row["cost"]).quantize(Decimal("0.01"))
        available_qty: int | None = int(row["available_qty"]) if row["available_qty"] is not None else None
        reserved_qty: int | None = int(row["reserved_qty"]) if row["reserved_qty"] is not None else None

        if not product_name.strip() or not category.strip():
            issues.append(
                CatalogHealthIssue(
                    sku_code=sku_code,
                    product_name=product_name or "未命名商品",
                    category=category or "未分类",
                    status=status,
                    issue_code="missing_metadata",
                    severity="warning",
                    title="商品名称或类目缺失",
                    detail="SPU 商品名称或所属类目为空，会影响检索归类与报表分组。",
                    suggestion="请在商品资料中补全商品名称与所属类目。",
                    suggested_action="none",
                )
            )

        if current_price <= Decimal("0.00") or cost_price <= Decimal("0.00"):
            issues.append(
                CatalogHealthIssue(
                    sku_code=sku_code,
                    product_name=product_name,
                    category=category,
                    status=status,
                    issue_code="invalid_price_or_cost",
                    severity="error",
                    title="售价或成本价异常",
                    detail=f"当前售价 ¥{current_price:.2f}，成本 ¥{cost_price:.2f}，存在非正数定价配置。",
                    suggestion="建议核对成本录入，并通过调价申请调整至合规售价。",
                    suggested_action="price_change",
                )
            )
        elif status == "active":
            if current_price <= cost_price:
                issues.append(
                    CatalogHealthIssue(
                        sku_code=sku_code,
                        product_name=product_name,
                        category=category,
                        status=status,
                        issue_code="negative_margin",
                        severity="error",
                        title="售价不高于成本（毛利倒挂）",
                        detail=(
                            f"当前售价 ¥{current_price:.2f} ≤ 成本价 ¥{cost_price:.2f}，"
                            "每售出 1 件即产生亏损或零毛利。"
                        ),
                        suggestion="建议尽快评估提价并通过人工审批更新常规售价。",
                        suggested_action="price_change",
                    )
                )
            else:
                margin_ratio = (current_price - cost_price) / current_price
                if margin_ratio < LOW_MARGIN_THRESHOLD:
                    margin_pct = (margin_ratio * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                    issues.append(
                        CatalogHealthIssue(
                            sku_code=sku_code,
                            product_name=product_name,
                            category=category,
                            status=status,
                            issue_code="low_margin",
                            severity="warning",
                            title="毛利率偏低（低于 15%）",
                            detail=f"当前售价 ¥{current_price:.2f}，成本 ¥{cost_price:.2f}，毛利率仅 {margin_pct}%。",
                            suggestion="参加促销折扣时易击穿成本底线，建议核对定价策略。",
                            suggested_action="price_change",
                        )
                    )

        if status == "active" and available_qty is None:
            issues.append(
                CatalogHealthIssue(
                    sku_code=sku_code,
                    product_name=product_name,
                    category=category,
                    status=status,
                    issue_code="missing_inventory",
                    severity="error",
                    title="在售商品缺少库存快照",
                    detail="该 SKU 处于在售状态，但未建立库存快照记录，无法参与促销门槛与履约校验。",
                    suggestion="请前往库存与流水页执行期初建账或入库操作。",
                    suggested_action="inventory",
                )
            )
        elif status != "active" and (reserved_qty or 0) > 0:
            issues.append(
                CatalogHealthIssue(
                    sku_code=sku_code,
                    product_name=product_name,
                    category=category,
                    status=status,
                    issue_code="inactive_with_reserved",
                    severity="warning",
                    title="下架商品仍存在预占库存",
                    detail=f"当前状态为 {status}，但仍有 {reserved_qty} 件预占库存未释放。",
                    suggestion="请前往库存与流水页核对对应引用单据并释放多余预占。",
                    suggested_action="inventory",
                )
            )

        if status != "active":
            continue

        active_skus += 1
        units_sold = units_by_sku.get(sku_id, 0)
        daily_sales = (Decimal(units_sold) / Decimal(days)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if available_qty is None:
            target_by_sales = int(math.ceil(daily_sales * Decimal(safety_days))) if daily_sales > 0 else 0
            rec_qty = max(target_by_sales, LOW_STOCK_THRESHOLD)
            replenishments.append(
                ReplenishmentSuggestionItem(
                    sku_code=sku_code,
                    product_name=product_name,
                    category=category,
                    current_price=current_price,
                    cost_price=cost_price,
                    available_qty=None,
                    reserved_qty=reserved_qty,
                    units_sold=units_sold,
                    daily_sales=daily_sales,
                    days_of_supply=None,
                    safety_days=safety_days,
                    recommended_restock_qty=rec_qty,
                    priority="urgent",
                    reason="缺少库存快照记录，需先建账补录并按安全库存补货。",
                )
            )
            continue

        dos = (
            (Decimal(available_qty) / daily_sales).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            if daily_sales > Decimal("0.00")
            else None
        )
        is_low_stock = available_qty < LOW_STOCK_THRESHOLD
        target_by_sales = int(math.ceil(daily_sales * Decimal(safety_days))) if daily_sales > Decimal("0.00") else 0
        target_stock = max(target_by_sales, LOW_STOCK_THRESHOLD if is_low_stock else 0)
        rec_qty = max(0, target_stock - available_qty)

        if available_qty == 0 or is_low_stock or (dos is not None and dos < Decimal("7.0")):
            priority: str = "urgent"
            if available_qty == 0:
                reason = "当前可售库存为 0，已断货，需立即安排补货入库。"
            elif is_low_stock and dos is not None and dos < Decimal("7.0"):
                reason = (
                    f"当前可售 {available_qty} 件（低于低库存预警线 {LOW_STOCK_THRESHOLD} 件），"
                    f"预计仅够售 {dos} 天。"
                )
            elif is_low_stock:
                reason = f"当前可售 {available_qty} 件，低于低库存预警线 {LOW_STOCK_THRESHOLD} 件。"
            else:
                reason = f"按近 {days} 日日均销量 {daily_sales} 件计算，当前库存仅够售 {dos} 天（不足 7 天）。"
        elif rec_qty > 0:
            priority = "recommended"
            reason = f"预计可售 {dos} 天，低于 {safety_days} 天安全库存目标（需补足至 {target_stock} 件）。"
        else:
            priority = "healthy"
            reason = (
                f"预计可售 {dos} 天，当前库存充足。"
                if dos is not None
                else f"近 {days} 日暂无动销且库存 ≥ 低库存阈值，暂无需补货。"
            )

        replenishments.append(
            ReplenishmentSuggestionItem(
                sku_code=sku_code,
                product_name=product_name,
                category=category,
                current_price=current_price,
                cost_price=cost_price,
                available_qty=available_qty,
                reserved_qty=reserved_qty,
                units_sold=units_sold,
                daily_sales=daily_sales,
                days_of_supply=dos,
                safety_days=safety_days,
                recommended_restock_qty=rec_qty,
                priority=priority,  # type: ignore[arg-type]
                reason=reason,
            )
        )

    severity_rank = {"error": 0, "warning": 1}
    issues.sort(key=lambda item: (severity_rank[item.severity], item.sku_code))

    priority_rank = {"urgent": 0, "recommended": 1, "healthy": 2}
    replenishments.sort(
        key=lambda item: (
            priority_rank[item.priority],
            float(item.days_of_supply) if item.days_of_supply is not None else 999999.0,
            item.available_qty if item.available_qty is not None else -1,
            item.sku_code,
        )
    )

    error_issue_count = sum(1 for item in issues if item.severity == "error")
    urgent_count = sum(1 for item in replenishments if item.priority == "urgent")
    recommended_count = sum(1 for item in replenishments if item.priority == "recommended")
    total_rec_qty = sum(item.recommended_restock_qty for item in replenishments)

    methodology = (
        f"巡检口径：{shop_name}（{tz_name}）全量 SKU 售价/成本/库存快照；"
        f"补货口径：基于 {start_date:%m/%d}–{as_of:%m/%d}（近 {days} 日）支付件数计算日均销量，"
        f"按 {safety_days} 天安全库存与低库存阈值（{LOW_STOCK_THRESHOLD} 件）核算建议补货件数。"
    )

    return CatalogHealthResponse(
        shop_id=shop_id,
        shop_name=shop_name,
        timezone=tz_name,
        days=days,
        safety_days=safety_days,
        low_stock_threshold=LOW_STOCK_THRESHOLD,
        start_date=start_date,
        end_date=as_of,
        total_skus=len(sku_rows),
        active_skus=active_skus,
        issue_count=len(issues),
        error_issue_count=error_issue_count,
        urgent_restock_count=urgent_count,
        recommended_restock_count=recommended_count,
        total_recommended_qty=total_rec_qty,
        issues=issues,
        replenishment_items=replenishments,
        methodology=methodology,
    )
