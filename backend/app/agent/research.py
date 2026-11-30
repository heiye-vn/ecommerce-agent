import inspect
import json
import logging
import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_gateway import get_chat_client
from app.agent.tools import (
    ToolCallRecord,
    get_analytics_overview_tool,
    get_daily_report_tool,
    get_inventory_turnover_tool,
    get_promotion_review_tool,
    list_promotions_tool,
    query_catalog_tool,
    query_order_tool,
    query_sales_tool,
)
from app.core.config import AppSettings
from app.schemas.agent import (
    SKU_PATTERN,
    AgentAnswer,
    AnalyticsResearchReport,
    ResearchToolTraceItem,
)
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    DailyReportResponse,
    InventoryTurnoverResponse,
    PromotionReviewResponse,
)
from app.schemas.catalog import CatalogSku
from app.schemas.orders import SkuSales
from app.schemas.promotions import PromotionSummary

logger = logging.getLogger(__name__)

MAX_RESEARCH_STEPS = 4

StepCallback = Callable[[dict[str, Any]], Any]

TOOL_LABELS: dict[str, str] = {
    "get_analytics_overview": "经营概览与销量排行",
    "get_daily_report": "单日经营日报",
    "get_inventory_turnover": "库存周转与低库存预警",
    "list_promotions": "查询店铺促销列表",
    "get_promotion_review": "促销活动复盘分析",
    "query_catalog": "商品与库存快照查询",
    "query_sales": "单品近7日销量查询",
    "query_order": "订单售后只读诊断",
}

_DAYS_REGEX = re.compile(r"(?:最近|近|过去|前)?\s*([0-9]{1,2})\s*(?:天|日)")
_PROMO_NO_REGEX = re.compile(r"PRM-[0-9]{8}-[0-9]{2,}", re.IGNORECASE)
_REVIEW_SIGNAL = re.compile(r"(?:复盘|活动效果|促销效果|活动表现|PRM-|咖啡器具周|体验周|上次.*活动)")
_TURNOVER_SIGNAL = re.compile(r"(?:清仓|滞销|周转|低库存|缺货|补货|盘一下|周转慢)")
_DAILY_SIGNAL = re.compile(r"(?:日报|昨天|昨日)")
_OVERVIEW_SIGNAL = re.compile(r"(?:最好|排行|畅销|热销|概览|看板|GMV|销售额|客单价|退款率|销量|经营)")


def parse_window_days(message: str, *, default: int = 7) -> int:
    """从自然语言中提取分析窗口天数，并限制在 1~90 天范围内。"""
    match = _DAYS_REGEX.search(message)
    if match:
        days = int(match.group(1))
        return max(1, min(90, days))
    if "本月" in message or "月度" in message or "一个月" in message:
        return 30
    if "两周" in message or "半个月" in message:
        return 14
    if "本周" in message or "这周" in message or "一周" in message:
        return 7
    return max(1, min(90, default))


async def _notify_step(on_step: StepCallback | None, payload: dict[str, Any]) -> None:
    if on_step is None:
        return
    outcome = on_step(payload)
    if inspect.isawaitable(outcome):
        await outcome


class _OverviewArgs(BaseModel):
    days: int = Field(default=7, ge=1, le=90, description="统计天数，常用 7、14 或 30。")


class _DailyReportArgs(BaseModel):
    days_ago: int = Field(default=1, ge=0, le=30, description="距离业务日往前推几天，昨天为 1，当天为 0。")


class _TurnoverArgs(BaseModel):
    days: int = Field(default=7, ge=1, le=90, description="库存周转统计天数，常用 7 或 30。")


class _ListPromotionsArgs(BaseModel):
    pass


class _PromotionReviewArgs(BaseModel):
    promotion_id: int = Field(gt=0, description="促销活动主键 ID，可先通过 list_promotions 获取。")


class _CatalogArgs(BaseModel):
    keyword: str | None = Field(default=None, description="可选 SKU 编码、商品名称或类目关键词。")
    low_stock_only: bool = Field(default=False, description="是否仅返回低库存商品。")


class _SalesArgs(BaseModel):
    sku_code: str = Field(description="SKU 编码，例如 SKU-001。")


class _OrderArgs(BaseModel):
    order_no: str | None = Field(default=None, description="可选订单编号。")
    exception_only: bool = Field(default=False, description="是否仅筛选异常订单。")


class _ResearchToolbox:
    """将当前店铺上下文强制绑定在闭包中的受控只读工具集合。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        shop_id: int,
        business_day: date,
        timezone_name: str,
        on_step: StepCallback | None,
    ) -> None:
        self.session_factory = session_factory
        self.shop_id = shop_id
        self.business_day = business_day
        self.timezone_name = timezone_name
        self.on_step = on_step
        self.records: list[ToolCallRecord] = []
        self.overview: AnalyticsOverviewResponse | None = None
        self.daily_report: DailyReportResponse | None = None
        self.turnover: InventoryTurnoverResponse | None = None
        self.promotions: list[PromotionSummary] | None = None
        self.promotion_review: PromotionReviewResponse | None = None
        self.catalog_items: list[CatalogSku] | None = None
        self.sales_items: list[SkuSales] = []
        self.order_notes: list[str] = []

    async def call_overview(self, days: int = 7) -> dict[str, Any]:
        label = TOOL_LABELS["get_analytics_overview"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "get_analytics_overview", "title": label, "status": "running"},
        )
        res, record = await get_analytics_overview_tool(
            self.session_factory, shop_id=self.shop_id, as_of=self.business_day, days=days
        )
        self.records.append(record)
        self.overview = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "get_analytics_overview",
                "title": label,
                "detail": f"近 {res.days} 日销售额 ¥{res.paid_gmv:.2f}",
                "status": "done",
            },
        )
        return res.model_dump(mode="json")

    async def call_daily_report(self, days_ago: int = 1) -> dict[str, Any]:
        label = TOOL_LABELS["get_daily_report"]
        target_date = self.business_day - timedelta(days=max(0, min(30, days_ago)))
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "get_daily_report", "title": label, "status": "running"},
        )
        res, record = await get_daily_report_tool(
            self.session_factory, shop_id=self.shop_id, report_date=target_date
        )
        self.records.append(record)
        self.daily_report = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "get_daily_report",
                "title": label,
                "detail": f"{target_date:%m/%d} 支付 ¥{res.metrics.paid_gmv:.2f}",
                "status": "done",
            },
        )
        return res.model_dump(mode="json")

    async def call_turnover(self, days: int = 7) -> dict[str, Any]:
        label = TOOL_LABELS["get_inventory_turnover"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "get_inventory_turnover", "title": label, "status": "running"},
        )
        res, record = await get_inventory_turnover_tool(
            self.session_factory, shop_id=self.shop_id, as_of=self.business_day, days=days
        )
        self.records.append(record)
        self.turnover = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "get_inventory_turnover",
                "title": label,
                "detail": f"{len(res.items)} 个 SKU · {res.low_stock_count} 个低库存",
                "status": "done",
            },
        )
        return res.model_dump(mode="json")

    async def call_list_promotions(self) -> list[dict[str, Any]]:
        label = TOOL_LABELS["list_promotions"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "list_promotions", "title": label, "status": "running"},
        )
        res, record = await list_promotions_tool(self.session_factory, shop_id=self.shop_id)
        self.records.append(record)
        self.promotions = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "list_promotions",
                "title": label,
                "detail": f"共 {len(res)} 档活动",
                "status": "done",
            },
        )
        return [
            {
                "id": item.id,
                "promotion_no": item.promotion_no,
                "name": item.name,
                "status": item.status,
                "sku_code": item.sku_code,
                "starts_at": item.starts_at.isoformat(),
                "ends_at": item.ends_at.isoformat(),
            }
            for item in res
        ]

    async def call_promotion_review(self, promotion_id: int) -> dict[str, Any]:
        label = TOOL_LABELS["get_promotion_review"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "get_promotion_review", "title": label, "status": "running"},
        )
        res, record = await get_promotion_review_tool(
            self.session_factory, shop_id=self.shop_id, promotion_id=promotion_id
        )
        self.records.append(record)
        self.promotion_review = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "get_promotion_review",
                "title": label,
                "detail": f"{res.promotion_no} 活动 {res.promo_units} 件 vs 基线 {res.baseline_units} 件",
                "status": "done",
            },
        )
        return res.model_dump(mode="json")

    async def call_catalog(
        self, keyword: str | None = None, low_stock_only: bool = False
    ) -> list[dict[str, Any]]:
        label = TOOL_LABELS["query_catalog"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "query_catalog", "title": label, "status": "running"},
        )
        res, record = await query_catalog_tool(
            self.session_factory,
            shop_id=self.shop_id,
            keyword=keyword,
            low_stock_only=low_stock_only,
        )
        self.records.append(record)
        self.catalog_items = res
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "query_catalog",
                "title": label,
                "detail": f"命中 {len(res)} 个 SKU",
                "status": "done",
            },
        )
        return [item.model_dump(mode="json") for item in res]

    async def call_sales(self, sku_code: str) -> dict[str, Any]:
        label = TOOL_LABELS["query_sales"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "query_sales", "title": label, "status": "running"},
        )
        res, record = await query_sales_tool(
            self.session_factory,
            shop_id=self.shop_id,
            sku_code=sku_code.strip().upper(),
            as_of=self.business_day,
            timezone_name=self.timezone_name,
        )
        self.records.append(record)
        if res is not None:
            self.sales_items.append(res)
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "query_sales",
                "title": label,
                "detail": f"{sku_code.upper()} {res.units_sold} 件" if res else f"未找到 {sku_code}",
                "status": "done",
            },
        )
        return res.model_dump(mode="json") if res is not None else {"found": False, "sku_code": sku_code}

    async def call_order(
        self, order_no: str | None = None, exception_only: bool = False
    ) -> dict[str, Any]:
        label = TOOL_LABELS["query_order"]
        await _notify_step(
            self.on_step,
            {"step": "tool_call", "tool_name": "query_order", "title": label, "status": "running"},
        )
        ans, record = await query_order_tool(
            self.session_factory,
            shop_id=self.shop_id,
            order_no=order_no,
            exception_only=exception_only,
        )
        self.records.append(record)
        self.order_notes.append(ans.message)
        await _notify_step(
            self.on_step,
            {
                "step": "tool_call",
                "tool_name": "query_order",
                "title": label,
                "detail": ans.message[:40],
                "status": "done",
            },
        )
        return ans.model_dump(mode="json")

    def as_langchain_tools(self) -> list[StructuredTool]:
        return [
            StructuredTool.from_function(
                coroutine=self.call_overview,
                name="get_analytics_overview",
                description="查询当前店铺经营概览（销售额GMV、订单数、客单价、退款率、热销SKU排行）。",
                args_schema=_OverviewArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_daily_report,
                name="get_daily_report",
                description="查询指定自然日的店铺经营日报与事实摘要。",
                args_schema=_DailyReportArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_turnover,
                name="get_inventory_turnover",
                description="查询在售SKU库存周转率、可售库存与低库存预警异常。",
                args_schema=_TurnoverArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_list_promotions,
                name="list_promotions",
                description="列出当前店铺所有促销活动编号、名称、状态和参与SKU。",
                args_schema=_ListPromotionsArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_promotion_review,
                name="get_promotion_review",
                description="复盘指定促销活动期间与基线期销量/GMV对比效果。",
                args_schema=_PromotionReviewArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_catalog,
                name="query_catalog",
                description="只读查询商品SKU售价、可售库存与预占库存快照。",
                args_schema=_CatalogArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_sales,
                name="query_sales",
                description="查询单个SKU最近7个完整自然日销量。",
                args_schema=_SalesArgs,
            ),
            StructuredTool.from_function(
                coroutine=self.call_order,
                name="query_order",
                description="只读查询单笔订单或筛选异常订单。",
                args_schema=_OrderArgs,
            ),
        ]

    def build_report(self, *, shop_name: str, summary_override: str | None = None) -> AgentAnswer:
        facts: list[str] = []
        suggestions: list[str] = []
        methodologies: list[str] = []
        windows: list[str] = []
        headlines: list[str] = []

        if self.overview is not None:
            ov = self.overview
            windows.append(f"{ov.start_date:%m/%d}–{ov.end_date:%m/%d}（近 {ov.days} 日）")
            top_desc = "、".join(
                f"{item.sku_code}（{item.product_name}，{item.units_sold} 件，¥{item.paid_gmv:,.2f}）"
                for item in ov.sku_ranking[:3]
            )
            facts.append(
                f"近 {ov.days} 日支付 GMV ¥{ov.paid_gmv:,.2f}，成交 {ov.paid_orders} 笔订单，"
                f"客单价 ¥{ov.avg_order_value:,.2f}，退款率 {ov.refund_rate:.2f}%。"
            )
            if top_desc:
                facts.append(f"热销排行前 3：{top_desc}。")
            headlines.append(f"近 {ov.days} 日经营与热销分析")
            methodologies.append(ov.methodology)

        if self.turnover is not None:
            tv = self.turnover
            windows.append(f"周转窗口 {tv.start_date:%m/%d}–{tv.end_date:%m/%d}")
            slow_items = [
                item
                for item in tv.items
                if item.available_qty >= 100 and item.turnover_rate <= Decimal("0.50")
            ]
            slow_items.sort(key=lambda item: (item.turnover_rate, -item.available_qty))
            if slow_items:
                slow_desc = "、".join(
                    f"{item.sku_code}（{item.product_name}，可售 {item.available_qty} 件，"
                    f"周转率 {item.turnover_rate:.2f}）"
                    for item in slow_items[:3]
                )
                facts.append(f"库存充裕且周转偏慢：{slow_desc}。")
                suggestions.append(
                    f"清仓/动销建议：可优先评估对 {slow_items[0].sku_code} 发起适度折扣促销预览"
                    "（需满足 ≥100 件库存与毛利底线并经人工审批）。"
                )
            else:
                facts.append(
                    f"在售 {len(tv.items)} 个 SKU 整体库存周转率 {tv.overall_turnover_rate:.2f} 次，"
                    f"可售总库存 {tv.total_available_qty} 件。"
                )
            low_items = [item for item in tv.items if item.low_stock]
            if low_items:
                low_desc = "、".join(f"{item.sku_code}（可售 {item.available_qty} 件）" for item in low_items[:3])
                facts.append(f"低库存预警（<{tv.low_stock_threshold} 件）：{low_desc}。")
                suggestions.append(f"补货建议：优先在商品运营页核查 {low_items[0].sku_code} 的库存流水并评估补货入库。")
            headlines.append("库存周转与动销建议")
            methodologies.append(tv.methodology)

        if self.promotion_review is not None:
            rv = self.promotion_review
            windows.append(f"活动期 {rv.promo_start_date:%m/%d}–{rv.promo_end_date:%m/%d}")
            pct_text = f"{rv.units_change_pct:+}%" if rv.units_change_pct is not None else "基线为 0"
            facts.append(
                f"活动 {rv.promotion_name}（{rv.promotion_no}，状态 {rv.status}）累计售出 {rv.promo_units} 件"
                f"（GMV ¥{rv.promo_gmv:,.2f}），对照活动前 {rv.duration_days} 日基线 {rv.baseline_units} 件"
                f"（GMV ¥{rv.baseline_gmv:,.2f}），件数变化 {pct_text}。"
            )
            headlines.append(f"{rv.promotion_name}效果复盘")
            methodologies.append(rv.methodology)
            suggestions.append(rv.review_note)

        if self.daily_report is not None:
            dr = self.daily_report
            windows.append(f"日报 {dr.metrics.report_date:%Y-%m-%d}")
            facts.extend(dr.facts)
            suggestions.extend(dr.recommendations)
            headlines.append(dr.headline)
            methodologies.append(dr.methodology)

        if self.catalog_items is not None:
            active_sample = "、".join(
                f"{item.sku_code}（¥{item.current_price:.2f} / 可售 {item.available_qty or 0} 件）"
                for item in self.catalog_items[:4]
            )
            if active_sample:
                facts.append(f"商品与库存快照：{active_sample}。")

        for sale in self.sales_items:
            facts.append(
                f"{sale.sku_code} 近 7 个完整自然日（{sale.start_date} 至 {sale.end_date}）售出 {sale.units_sold} 件。"
            )

        facts.extend(self.order_notes)

        if not suggestions:
            suggestions.append("当前仅输出只读经营事实，如需发起促销或调价，请明确指定单个 SKU 与方案参数。")

        traces = [
            ResearchToolTraceItem(
                tool_name=rec.tool_name,
                label=TOOL_LABELS.get(rec.tool_name, rec.tool_name),
                summary=json.dumps(rec.response_summary or {}, ensure_ascii=False),
                duration_ms=rec.duration_ms,
                status="succeeded" if rec.status == "succeeded" else "failed",
            )
            for rec in self.records
        ]
        tools_used = list(dict.fromkeys(rec.tool_name for rec in self.records))
        headline = " · ".join(dict.fromkeys(headlines)) or f"{shop_name}只读经营研究报告"
        methodology = " ".join(dict.fromkeys(methodologies)) or f"统计范围：{shop_name} 只读数据库实时聚合。"
        data_window = " | ".join(dict.fromkeys(windows)) or None

        report = AnalyticsResearchReport(
            headline=headline,
            facts=facts,
            suggestions=suggestions,
            methodology=methodology,
            data_window=data_window,
            tools_used=tools_used,
            tool_traces=traces,
        )
        default_message = summary_override or (
            f"【{headline}】\n"
            + "\n".join(f"- {item}" for item in facts[:4])
            + ("\n\n建议：" + suggestions[0] if suggestions else "")
        )
        return AgentAnswer(
            kind="analytics_report",
            message=default_message,
            tool_calls=len(self.records),
            analytics_report=report,
        )


def _pick_target_promotion(
    promotions: list[PromotionSummary], message: str
) -> PromotionSummary | None:
    if not promotions:
        return None
    no_match = _PROMO_NO_REGEX.search(message)
    if no_match:
        target_no = no_match.group().upper()
        for promo in promotions:
            if promo.promotion_no.upper() == target_no:
                return promo
    for promo in promotions:
        if promo.name and promo.name in message:
            return promo
    for preferred_status in ("completed", "active", "scheduled"):
        for promo in promotions:
            if promo.status == preferred_status:
                return promo
    return promotions[0]


async def _run_deterministic_plan(message: str, toolbox: _ResearchToolbox) -> None:
    days = parse_window_days(message, default=7)
    sku_matches = [m.group().upper() for m in SKU_PATTERN.finditer(message)]

    if _REVIEW_SIGNAL.search(message):
        promos = await toolbox.call_list_promotions()
        if promos:
            target = _pick_target_promotion(toolbox.promotions or [], message)
            if target is not None:
                await toolbox.call_promotion_review(target.id)
                if "库存" in message or "清仓" in message or "再做" in message or target.sku_code:
                    await toolbox.call_catalog(keyword=target.sku_code)
        return

    if _TURNOVER_SIGNAL.search(message):
        await toolbox.call_turnover(days=days)
        await toolbox.call_catalog(keyword=sku_matches[0] if len(sku_matches) == 1 else None)
        if _OVERVIEW_SIGNAL.search(message):
            await toolbox.call_overview(days=days)
        return

    if _DAILY_SIGNAL.search(message):
        days_ago = 0 if ("今天" in message or "今日" in message) else 1
        await toolbox.call_daily_report(days_ago=days_ago)
        return

    await toolbox.call_overview(days=days)
    if len(sku_matches) == 1:
        await toolbox.call_catalog(keyword=sku_matches[0])


async def _run_llm_tool_loop(
    message: str,
    toolbox: _ResearchToolbox,
    *,
    shop_name: str,
    business_day: date,
    settings: AppSettings | None,
) -> str | None:
    client_info = get_chat_client(settings)
    if client_info is None:
        return None
    client, _provider, _model = client_info
    lc_tools = toolbox.as_langchain_tools()
    tool_map = {tool.name: tool for tool in lc_tools}

    system_prompt = (
        f"你是电商运营只读分析助手。当前店铺：{shop_name}，业务基准日：{business_day.isoformat()}。\n"
        "请按需调用只读工具获取真实数据库事实，最多连续调用 4 轮工具。\n"
        "严格要求：\n"
        "1. 只能使用返回结果里的真实数字，严禁编造销量、价格、库存或活动编号；\n"
        "2. 清晰区分「数据事实」与「运营建议」；\n"
        "3. 明确告知不能直接改价、扣减库存或批准审批。"
    )
    conversation: list[Any] = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=message),
    ]
    bound_client = client.bind_tools(lc_tools)
    final_text: str | None = None

    for _step in range(MAX_RESEARCH_STEPS):
        ai_msg = await bound_client.ainvoke(conversation)
        conversation.append(ai_msg)
        tool_calls = getattr(ai_msg, "tool_calls", None) or []
        if not tool_calls:
            raw = getattr(ai_msg, "content", "")
            final_text = raw.strip() if isinstance(raw, str) and raw.strip() else None
            break

        for call in tool_calls:
            name = str(call.get("name") or "")
            call_id = str(call.get("id") or name)
            args = call.get("args") or {}
            target_tool = tool_map.get(name)
            if target_tool is None:
                conversation.append(
                    ToolMessage(
                        content=json.dumps({"error": f"Tool {name} is not allowed"}, ensure_ascii=False),
                        tool_call_id=call_id,
                    )
                )
                continue
            try:
                result = await target_tool.ainvoke(args)
                conversation.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False),
                        tool_call_id=call_id,
                    )
                )
            except Exception as exc:
                logger.warning("Read-only research tool %s failed: %s", name, type(exc).__name__)
                conversation.append(
                    ToolMessage(
                        content=json.dumps({"error": f"Tool failed: {type(exc).__name__}"}, ensure_ascii=False),
                        tool_call_id=call_id,
                    )
                )

    if final_text is None and toolbox.records:
        summary_msg = await client.ainvoke(
            conversation + [HumanMessage(content="请基于以上只读工具结果给出简洁中文结论，区分事实与建议。")]
        )
        raw = getattr(summary_msg, "content", "")
        if isinstance(raw, str) and raw.strip():
            final_text = raw.strip()
    return final_text


async def run_readonly_research(
    message: str,
    *,
    shop_id: int,
    shop_name: str,
    business_day: date,
    timezone_name: str,
    session_factory: async_sessionmaker[AsyncSession],
    settings: AppSettings | None = None,
    use_llm_planner: bool = True,
    on_step: StepCallback | None = None,
) -> tuple[AgentAnswer, list[ToolCallRecord]]:
    """受控多步只读研究编排：优先使用 LLM 工具循环，失败或离线时降级到确定性只读工具链。"""
    toolbox = _ResearchToolbox(
        session_factory=session_factory,
        shop_id=shop_id,
        business_day=business_day,
        timezone_name=timezone_name,
        on_step=on_step,
    )
    summary_override: str | None = None
    if use_llm_planner:
        try:
            summary_override = await _run_llm_tool_loop(
                message,
                toolbox,
                shop_name=shop_name,
                business_day=business_day,
                settings=settings,
            )
        except Exception as exc:
            logger.warning("LLM research loop fell back to deterministic plan: %s", type(exc).__name__)
            summary_override = None

    if not toolbox.records:
        await _run_deterministic_plan(message, toolbox)

    return toolbox.build_report(shop_name=shop_name, summary_override=summary_override), toolbox.records
