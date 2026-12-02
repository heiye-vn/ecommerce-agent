from datetime import date
from time import perf_counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import tools as local_tools
from app.agent.tools import ToolCallRecord
from app.core.clock import DEFAULT_SHOP_TIMEZONE
from app.core.config import AppSettings
from app.mcp_server.client import CommerceMCPClient
from app.models.org import Role
from app.schemas.agent import AgentAnswer, KnowledgeQaResult
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    DailyReportResponse,
    InventoryTurnoverResponse,
    PromotionReviewResponse,
)
from app.schemas.catalog import CatalogHealthResponse, CatalogSku
from app.schemas.orders import SkuSales
from app.schemas.promotions import PromotionSummary


def should_use_mcp_transport(settings: AppSettings | None) -> bool:
    return settings is not None and settings.agent_tool_transport == "mcp"


def build_mcp_client(settings: AppSettings) -> CommerceMCPClient:
    """构建标准 MCP Streamable HTTP 客户端（测试可通过 monkeypatch 注入 asgi_app）。"""
    return CommerceMCPClient(
        server_url=settings.mcp_server_url,
        auth_token=settings.mcp_auth_token,
    )


async def _call_mcp(
    settings: AppSettings,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    summary_keys: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], ToolCallRecord]:
    started = perf_counter()
    client = build_mcp_client(settings)
    data = await client.call_tool(tool_name, arguments)
    elapsed_ms = int((perf_counter() - started) * 1000)
    summary = {"transport": "mcp", **(summary_keys or {})}
    return data, ToolCallRecord(
        tool_name=tool_name,
        request_json=arguments,
        response_summary=summary,
        status="succeeded",
        duration_ms=elapsed_ms,
    )


async def query_sales_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    sku_code: str,
    as_of: date,
    timezone_name: str = DEFAULT_SHOP_TIMEZONE,
    settings: AppSettings | None = None,
) -> tuple[SkuSales | None, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="query_sales",
            arguments={
                "shop_id": shop_id,
                "sku_code": sku_code,
                "as_of": as_of.isoformat(),
                "timezone_name": timezone_name,
            },
        )
        raw_sales = raw.get("sales")
        sales = SkuSales.model_validate(raw_sales) if isinstance(raw_sales, dict) else None
        summary = dict(record.response_summary or {})
        summary["found"] = sales is not None
        summary["sku_code"] = sku_code
        if sales is not None:
            summary["units_sold"] = sales.units_sold
        return sales, ToolCallRecord(
            tool_name=record.tool_name,
            request_json=record.request_json,
            response_summary=summary,
            status="succeeded",
            duration_ms=record.duration_ms,
        )
    return await local_tools.query_sales_tool(
        session_factory,
        shop_id=shop_id,
        sku_code=sku_code,
        as_of=as_of,
        timezone_name=timezone_name,
    )


async def get_analytics_overview_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    as_of: date,
    days: int = 7,
    settings: AppSettings | None = None,
) -> tuple[AnalyticsOverviewResponse, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="get_analytics_overview",
            arguments={"shop_id": shop_id, "as_of": as_of.isoformat(), "days": days},
        )
        parsed = AnalyticsOverviewResponse.model_validate(raw)
        summary = dict(record.response_summary or {})
        summary.update({"days": parsed.days, "paid_orders": parsed.paid_orders})
        return parsed, ToolCallRecord(
            tool_name=record.tool_name,
            request_json=record.request_json,
            response_summary=summary,
            status="succeeded",
            duration_ms=record.duration_ms,
        )
    return await local_tools.get_analytics_overview_tool(
        session_factory,
        shop_id=shop_id,
        as_of=as_of,
        days=days,
    )


async def get_daily_report_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    report_date: date,
    settings: AppSettings | None = None,
) -> tuple[DailyReportResponse, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="get_daily_report",
            arguments={"shop_id": shop_id, "report_date": report_date.isoformat()},
        )
        parsed = DailyReportResponse.model_validate(raw)
        return parsed, record
    return await local_tools.get_daily_report_tool(
        session_factory,
        shop_id=shop_id,
        report_date=report_date,
    )


async def get_inventory_turnover_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    as_of: date,
    days: int = 7,
    settings: AppSettings | None = None,
) -> tuple[InventoryTurnoverResponse, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="get_inventory_turnover",
            arguments={"shop_id": shop_id, "as_of": as_of.isoformat(), "days": days},
        )
        parsed = InventoryTurnoverResponse.model_validate(raw)
        return parsed, record
    return await local_tools.get_inventory_turnover_tool(
        session_factory,
        shop_id=shop_id,
        as_of=as_of,
        days=days,
    )


async def get_catalog_health_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    as_of: date,
    days: int = 7,
    safety_days: int = 14,
    settings: AppSettings | None = None,
) -> tuple[CatalogHealthResponse, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="get_catalog_health",
            arguments={
                "shop_id": shop_id,
                "as_of": as_of.isoformat(),
                "days": days,
                "safety_days": safety_days,
            },
        )
        parsed = CatalogHealthResponse.model_validate(raw)
        return parsed, record
    return await local_tools.get_catalog_health_tool(
        session_factory,
        shop_id=shop_id,
        as_of=as_of,
        days=days,
        safety_days=safety_days,
    )


async def list_promotions_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    settings: AppSettings | None = None,
) -> tuple[list[PromotionSummary], ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="list_promotions",
            arguments={"shop_id": shop_id},
        )
        items = [PromotionSummary.model_validate(item) for item in (raw.get("items") or [])]
        return items, record
    return await local_tools.list_promotions_tool(session_factory, shop_id=shop_id)


async def get_promotion_review_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    promotion_id: int,
    settings: AppSettings | None = None,
) -> tuple[PromotionReviewResponse, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="get_promotion_review",
            arguments={"shop_id": shop_id, "promotion_id": promotion_id},
        )
        parsed = PromotionReviewResponse.model_validate(raw)
        return parsed, record
    return await local_tools.get_promotion_review_tool(
        session_factory,
        shop_id=shop_id,
        promotion_id=promotion_id,
    )


async def query_catalog_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    keyword: str | None = None,
    low_stock_only: bool = False,
    settings: AppSettings | None = None,
) -> tuple[list[CatalogSku], ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="query_catalog",
            arguments={
                "shop_id": shop_id,
                "keyword": keyword,
                "low_stock_only": low_stock_only,
            },
        )
        items = [CatalogSku.model_validate(item) for item in (raw.get("items") or [])]
        return items, record
    return await local_tools.query_catalog_tool(
        session_factory,
        shop_id=shop_id,
        keyword=keyword,
        low_stock_only=low_stock_only,
    )


async def query_order_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    shop_id: int,
    order_no: str | None = None,
    exception_only: bool = False,
    settings: AppSettings | None = None,
) -> tuple[AgentAnswer, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="query_order",
            arguments={
                "shop_id": shop_id,
                "order_no": order_no,
                "exception_only": exception_only,
            },
        )
        parsed = AgentAnswer.model_validate(raw.get("answer") or {})
        summary = dict(record.response_summary or {})
        summary["mode"] = parsed.order_result.mode if parsed.order_result else "empty"
        summary["count"] = len(parsed.order_result.items) if parsed.order_result else 0
        return parsed, ToolCallRecord(
            tool_name=record.tool_name,
            request_json=record.request_json,
            response_summary=summary,
            status="succeeded",
            duration_ms=record.duration_ms,
        )
    return await local_tools.query_order_tool(
        session_factory,
        shop_id=shop_id,
        order_no=order_no,
        exception_only=exception_only,
    )


async def search_knowledge_via_transport(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    organization_id: int,
    shop_id: int,
    actor_roles: list[Role],
    query: str,
    settings: AppSettings | None = None,
    top_n: int = 4,
) -> tuple[KnowledgeQaResult, ToolCallRecord]:
    if should_use_mcp_transport(settings):
        assert settings is not None
        raw, record = await _call_mcp(
            settings,
            tool_name="search_knowledge",
            arguments={
                "organization_id": organization_id,
                "shop_id": shop_id,
                "actor_roles": [r.value for r in actor_roles],
                "query": query,
                "top_n": top_n,
            },
        )
        parsed = KnowledgeQaResult.model_validate(raw)
        summary = dict(record.response_summary or {})
        summary["hit_count"] = len(parsed.citations)
        summary["doc_nos"] = [c.doc_no for c in parsed.citations]
        return parsed, ToolCallRecord(
            tool_name=record.tool_name,
            request_json=record.request_json,
            response_summary=summary,
            status="succeeded",
            duration_ms=record.duration_ms,
        )
    return await local_tools.search_knowledge_tool(
        session_factory,
        organization_id=organization_id,
        shop_id=shop_id,
        actor_roles=actor_roles,
        query=query,
        settings=settings,
        top_n=top_n,
    )
