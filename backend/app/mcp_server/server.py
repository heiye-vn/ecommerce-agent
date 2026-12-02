import hmac
import json
from collections.abc import Callable
from contextvars import ContextVar
from datetime import date
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import tools as agent_tools
from app.core.clock import DEFAULT_SHOP_TIMEZONE
from app.core.config import AppSettings
from app.models.org import Role

_session_factory_var: ContextVar[async_sessionmaker[AsyncSession] | None] = ContextVar(
    "mcp_session_factory", default=None
)
_settings_var: ContextVar[AppSettings | None] = ContextVar("mcp_settings", default=None)

# 严禁通过 MCP 暴露任何审批裁决（approve/reject）或直接写业务表操作
READONLY_MCP_TOOL_NAMES: tuple[str, ...] = (
    "query_sales",
    "get_analytics_overview",
    "get_daily_report",
    "get_inventory_turnover",
    "get_catalog_health",
    "list_promotions",
    "get_promotion_review",
    "query_catalog",
    "query_order",
    "search_knowledge",
)


def _require_session_factory() -> async_sessionmaker[AsyncSession]:
    factory = _session_factory_var.get()
    if factory is None:
        raise RuntimeError("MCP session_factory is not bound to the current request context")
    return factory


def _parse_roles(raw_roles: list[str] | None) -> list[Role]:
    if not raw_roles:
        return [Role.OPERATOR]
    resolved: list[Role] = []
    for item in raw_roles:
        try:
            resolved.append(Role(item))
        except ValueError:
            continue
    return resolved or [Role.OPERATOR]


def create_mcp_server(*, streamable_http_path: str = "/") -> FastMCP:
    """创建暴露本店受控只读业务工具的标准 MCP Streamable HTTP Server。"""
    mcp = FastMCP(
        "CommerceAgentMCP",
        instructions=(
            "CommerceAgent 电商运营沙箱只读工具服务。所有工具强制受 shop_id 租户隔离约束，"
            "绝不提供审批裁决或业务表写入能力。"
        ),
        streamable_http_path=streamable_http_path,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool(name="query_sales")
    async def mcp_query_sales(
        shop_id: int,
        sku_code: str,
        as_of: str,
        timezone_name: str = DEFAULT_SHOP_TIMEZONE,
    ) -> dict[str, Any]:
        """只读查询指定店铺单个 SKU 在截至日期前 7 个完整自然日的销量。"""
        sales, _record = await agent_tools.query_sales_tool(
            _require_session_factory(),
            shop_id=shop_id,
            sku_code=sku_code,
            as_of=date.fromisoformat(as_of),
            timezone_name=timezone_name,
        )
        return {
            "found": sales is not None,
            "sales": sales.model_dump(mode="json") if sales is not None else None,
        }

    @mcp.tool(name="get_analytics_overview")
    async def mcp_get_analytics_overview(
        shop_id: int,
        as_of: str,
        days: int = 7,
    ) -> dict[str, Any]:
        """只读查询当前店铺经营概览（GMV、已支付订单数、退款率与 SKU 销量排行）。"""
        res, _record = await agent_tools.get_analytics_overview_tool(
            _require_session_factory(),
            shop_id=shop_id,
            as_of=date.fromisoformat(as_of),
            days=days,
        )
        return res.model_dump(mode="json")

    @mcp.tool(name="get_daily_report")
    async def mcp_get_daily_report(
        shop_id: int,
        report_date: str,
    ) -> dict[str, Any]:
        """只读查询当前店铺指定自然日的经营日报与事实摘要。"""
        res, _record = await agent_tools.get_daily_report_tool(
            _require_session_factory(),
            shop_id=shop_id,
            report_date=date.fromisoformat(report_date),
        )
        return res.model_dump(mode="json")

    @mcp.tool(name="get_inventory_turnover")
    async def mcp_get_inventory_turnover(
        shop_id: int,
        as_of: str,
        days: int = 7,
    ) -> dict[str, Any]:
        """只读查询在售 SKU 库存周转率与低库存预警清单。"""
        res, _record = await agent_tools.get_inventory_turnover_tool(
            _require_session_factory(),
            shop_id=shop_id,
            as_of=date.fromisoformat(as_of),
            days=days,
        )
        return res.model_dump(mode="json")

    @mcp.tool(name="get_catalog_health")
    async def mcp_get_catalog_health(
        shop_id: int,
        as_of: str,
        days: int = 7,
        safety_days: int = 14,
    ) -> dict[str, Any]:
        """只读巡检本店商品资料完整性、毛利风险与基于日均销量的安全库存补货建议。"""
        res, _record = await agent_tools.get_catalog_health_tool(
            _require_session_factory(),
            shop_id=shop_id,
            as_of=date.fromisoformat(as_of),
            days=days,
            safety_days=safety_days,
        )
        return res.model_dump(mode="json")

    @mcp.tool(name="list_promotions")
    async def mcp_list_promotions(shop_id: int) -> dict[str, Any]:
        """只读查询当前店铺促销活动列表。"""
        rows, _record = await agent_tools.list_promotions_tool(
            _require_session_factory(),
            shop_id=shop_id,
        )
        return {"items": [item.model_dump(mode="json") for item in rows]}

    @mcp.tool(name="get_promotion_review")
    async def mcp_get_promotion_review(shop_id: int, promotion_id: int) -> dict[str, Any]:
        """只读查询指定促销活动期与基线期对比复盘效果。"""
        res, _record = await agent_tools.get_promotion_review_tool(
            _require_session_factory(),
            shop_id=shop_id,
            promotion_id=promotion_id,
        )
        return res.model_dump(mode="json")

    @mcp.tool(name="query_catalog")
    async def mcp_query_catalog(
        shop_id: int,
        keyword: str | None = None,
        low_stock_only: bool = False,
    ) -> dict[str, Any]:
        """只读检索本店商品 SKU 售价与库存快照。"""
        rows, _record = await agent_tools.query_catalog_tool(
            _require_session_factory(),
            shop_id=shop_id,
            keyword=keyword,
            low_stock_only=low_stock_only,
        )
        return {"items": [item.model_dump(mode="json") for item in rows]}

    @mcp.tool(name="query_order")
    async def mcp_query_order(
        shop_id: int,
        order_no: str | None = None,
        exception_only: bool = False,
    ) -> dict[str, Any]:
        """只读排查指定订单或当前店铺异常订单售后诊断信息。"""
        answer, _record = await agent_tools.query_order_tool(
            _require_session_factory(),
            shop_id=shop_id,
            order_no=order_no,
            exception_only=exception_only,
        )
        return {"answer": answer.model_dump(mode="json")}

    @mcp.tool(name="search_knowledge")
    async def mcp_search_knowledge(
        organization_id: int,
        shop_id: int,
        actor_roles: list[str],
        query: str,
        top_n: int = 4,
    ) -> dict[str, Any]:
        """只读混合检索当前角色权限可见的店铺运营/售后规则文档。"""
        qa_result, _record = await agent_tools.search_knowledge_tool(
            _require_session_factory(),
            organization_id=organization_id,
            shop_id=shop_id,
            actor_roles=_parse_roles(actor_roles),
            query=query,
            settings=_settings_var.get(),
            top_n=top_n,
        )
        return qa_result.model_dump(mode="json")

    return mcp


def _extract_mcp_bearer_token(headers: list[tuple[bytes, bytes]]) -> str | None:
    for raw_key, raw_val in headers:
        key = raw_key.decode("latin-1").lower()
        val = raw_val.decode("latin-1").strip()
        if key == "authorization" and val.lower().startswith("bearer "):
            return val[7:].strip()
        if key == "x-mcp-token" and val:
            return val
    return None


async def _send_json_error(send: Any, status: int, code: str, message: str) -> None:
    body = json.dumps({"code": code, "message": message}, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def create_mcp_asgi_dispatcher(
    *,
    get_subapp: Callable[[Any], Any],
    get_session_factory: Callable[[Any], async_sessionmaker[AsyncSession] | None],
    get_settings: Callable[[Any], AppSettings],
) -> Any:
    """构建挂载到 FastAPI /mcp 的可复用 ASGI 分发器（含可选 Token 鉴权与 ContextVar 注入）。"""

    async def mcp_asgi_dispatch(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            return
        app_obj = scope.get("app")
        settings = get_settings(app_obj)
        expected_token = settings.mcp_auth_token
        if expected_token:
            provided = _extract_mcp_bearer_token(list(scope.get("headers") or ()))
            if not provided or not hmac.compare_digest(provided, expected_token):
                await _send_json_error(
                    send,
                    401,
                    "MCP_UNAUTHORIZED",
                    "MCP 服务鉴权失败，请检查请求凭据。",
                )
                return

        subapp = get_subapp(app_obj)
        if subapp is None:
            await _send_json_error(
                send,
                503,
                "MCP_UNAVAILABLE",
                "MCP 服务尚未就绪。",
            )
            return

        session_factory = get_session_factory(app_obj)
        if session_factory is None:
            await _send_json_error(
                send,
                503,
                "MCP_DB_UNAVAILABLE",
                "数据库连接池尚未初始化。",
            )
            return

        sf_token = _session_factory_var.set(session_factory)
        st_token = _settings_var.set(settings)
        patched_scope = dict(scope)
        patched_scope["path"] = "/"
        patched_scope["raw_path"] = b"/"
        try:
            await subapp(patched_scope, receive, send)
        finally:
            _settings_var.reset(st_token)
            _session_factory_var.reset(sf_token)

    return mcp_asgi_dispatch
