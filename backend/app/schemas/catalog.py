from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CatalogSku(BaseModel):
    sku_id: int = 0
    product_id: int = 0
    spu_code: str = ""
    sku_code: str
    product_name: str
    category: str
    spec: str | None = None
    status: str
    cost: Decimal = Decimal("0.00")
    current_price: Decimal
    available_qty: int | None
    reserved_qty: int | None


class SkuPromotionBrief(BaseModel):
    id: int
    promotion_no: str
    name: str
    version: int
    status: str
    promotion_price: Decimal
    starts_at: datetime
    ends_at: datetime


class CatalogCheckItem(BaseModel):
    title: str
    detail: str
    ok: bool


class CatalogSkuDetail(CatalogSku):
    shop_id: int
    shop_name: str
    timezone: str
    sales_7d_units: int = 0
    sales_start_date: date | None = None
    sales_end_date: date | None = None
    last_price_changed_at: datetime | None = None
    last_inventory_synced_at: datetime | None = None
    checks: list[CatalogCheckItem] = Field(default_factory=list)
    promotions: list[SkuPromotionBrief] = Field(default_factory=list)


class CatalogSkuUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    product_name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=120)
    spec: str | None = Field(default=None, max_length=120)
    status: Literal["active", "inactive"]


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
