from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CatalogSku(BaseModel):
    sku_code: str
    product_name: str
    category: str
    status: str
    current_price: Decimal
    available_qty: int | None
    reserved_qty: int | None


class CatalogHealthIssue(BaseModel):
    sku_code: str
    product_name: str
    category: str
    status: str
    issue_code: Literal[
        "negative_margin",
        "low_margin",
        "invalid_price_or_cost",
        "missing_inventory",
        "inactive_with_reserved",
        "missing_metadata",
    ]
    severity: Literal["error", "warning"]
    title: str
    detail: str
    suggestion: str
    suggested_action: Literal["price_change", "inventory", "none"]


class ReplenishmentSuggestionItem(BaseModel):
    sku_code: str
    product_name: str
    category: str
    current_price: Decimal
    cost_price: Decimal
    available_qty: int | None
    reserved_qty: int | None
    units_sold: int
    daily_sales: Decimal
    days_of_supply: Decimal | None = None
    safety_days: int
    recommended_restock_qty: int
    priority: Literal["urgent", "recommended", "healthy"]
    reason: str


class CatalogHealthResponse(BaseModel):
    shop_id: int
    shop_name: str
    timezone: str
    days: int
    safety_days: int
    low_stock_threshold: int
    start_date: date
    end_date: date
    total_skus: int
    active_skus: int
    issue_count: int
    error_issue_count: int
    urgent_restock_count: int
    recommended_restock_count: int
    total_recommended_qty: int
    issues: list[CatalogHealthIssue] = Field(default_factory=list)
    replenishment_items: list[ReplenishmentSuggestionItem] = Field(default_factory=list)
    methodology: str
