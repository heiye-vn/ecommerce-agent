import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const session = {
  access_token: "stage7b-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

it("renders action_hints on analytics report and triggers promotion preview on click", async () => {
  const reportAnswer = {
    kind: "analytics_report",
    message: "近 7 日 SKU-011 周转偏慢，可考虑促销动销。",
    session_id: 401,
    task_id: 501,
    tool_calls: 1,
    analytics_report: {
      headline: "库存周转与动销建议",
      facts: ["SKU-011 可售 180 件，周转率 0.08。"],
      suggestions: ["建议评估对 SKU-011 发起适度折扣促销预览。"],
      methodology: "按店铺当地自然日统计。",
      data_window: "11/14–11/21（近 7 日）",
      tools_used: ["get_inventory_turnover"],
      tool_traces: [],
      action_hints: [
        {
          action_type: "promotion",
          sku_code: "SKU-011",
          product_name: "手冲壶",
          label: "起草 SKU-011 促销预览",
          prompt: "给 SKU-011 做 8 折、持续 3 天的促销",
        },
        {
          action_type: "restock_view",
          sku_code: "SKU-005",
          product_name: "挂耳咖啡",
          label: "前往 SKU-005 库存补货",
          target_route: "/catalog?tab=inventory&sku=SKU-005",
        },
      ],
      isolation_notice: "本分析仅基于本店只读数据库查询结果，未修改任何价格、库存、订单或提交审批。",
    },
  }

  const clarifyAnswer = {
    kind: "promotion_clarify",
    message: "请补充活动开始日期。",
    session_id: 401,
    task_id: 502,
    tool_calls: 1,
    promotion: {
      sku_code: "SKU-011",
      original_price: "299.00",
      cost_price: "120.00",
      promotion_price: "239.20",
      below_cost: false,
      risk_warnings: [],
      discount: "8",
      duration_days: 3,
      available_qty: 180,
      minimum_qty: 100,
      starts_at: null,
      ends_at: null,
      timezone: "Asia/Shanghai",
      conflict_check: "clear",
    },
  }

  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(session))
    .mockResolvedValueOnce(Response.json(reportAnswer))
    .mockResolvedValueOnce(Response.json(clarifyAnswer))

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/")
  render(<AppRouter />)

  fireEvent.change(await screen.findByRole("textbox", { name: "输入查数问题" }), {
    target: { value: "帮我盘一下周转慢的商品" },
  })
  fireEvent.click(screen.getByRole("button", { name: "发送" }))

  const draftBtn = await screen.findByRole("button", { name: "起草 SKU-011 促销预览" })
  expect(screen.getByRole("link", { name: "前往 SKU-005 库存补货" })).toHaveAttribute(
    "href",
    "/catalog?tab=inventory&sku=SKU-005",
  )

  fireEvent.click(draftBtn)
  expect(await screen.findByText("还缺开始日期")).toBeInTheDocument()
  expect(request).toHaveBeenNthCalledWith(3, "/api/shops/19/agent/query/stream", expect.objectContaining({
    body: JSON.stringify({ message: "给 SKU-011 做 8 折、持续 3 天的促销", session_id: 401 }),
  }))
})

it("displays catalog health issues and replenishment table and jumps to inventory tab", async () => {
  const catalogList = [
    {
      sku_code: "SKU-701",
      product_name: "负毛利单品",
      category: "测试类目",
      status: "active",
      current_price: "80.00",
      available_qty: 14,
      reserved_qty: 0,
    },
  ]
  const healthPayload = {
    shop_id: 19,
    shop_name: "轻食旗舰店",
    timezone: "Asia/Shanghai",
    days: 7,
    safety_days: 14,
    low_stock_threshold: 20,
    start_date: "2026-11-14",
    end_date: "2026-11-21",
    total_skus: 1,
    active_skus: 1,
    issue_count: 1,
    error_issue_count: 1,
    urgent_restock_count: 1,
    recommended_restock_count: 0,
    total_recommended_qty: 42,
    issues: [
      {
        sku_code: "SKU-701",
        product_name: "负毛利单品",
        category: "测试类目",
        status: "active",
        issue_code: "negative_margin",
        severity: "error",
        title: "售价不高于成本（毛利倒挂）",
        detail: "当前售价 ¥80.00 ≤ 成本价 ¥100.00。",
        suggestion: "建议尽快评估提价并通过人工审批更新常规售价。",
        suggested_action: "price_change",
      },
    ],
    replenishment_items: [
      {
        sku_code: "SKU-701",
        product_name: "负毛利单品",
        category: "测试类目",
        current_price: "80.00",
        cost_price: "100.00",
        available_qty: 14,
        reserved_qty: 0,
        units_sold: 28,
        daily_sales: "4.00",
        days_of_supply: "3.5",
        safety_days: 14,
        recommended_restock_qty: 42,
        priority: "urgent",
        reason: "预计仅够售 3.5 天。",
      },
    ],
    methodology: "巡检与补货计算口径说明。",
  }

  const request = vi.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes("/api/auth/refresh")) {
      return Promise.resolve(Response.json(session))
    }
    if (url.includes("/catalog/health")) {
      return Promise.resolve(Response.json(healthPayload))
    }
    if (url.endsWith("/catalog")) {
      return Promise.resolve(Response.json(catalogList))
    }
    if (url.includes("/inventory/movements")) {
      return Promise.resolve(Response.json([]))
    }
    if (url.endsWith("/inventory")) {
      return Promise.resolve(
        Response.json({
          low_stock_threshold: 20,
          low_stock_count: 1,
          items: [
            {
              sku_id: 1,
              sku_code: "SKU-701",
              product_name: "负毛利单品",
              category: "测试类目",
              status: "active",
              available_qty: 14,
              reserved_qty: 0,
              total_qty: 14,
              version: 1,
              low_stock: true,
              low_stock_threshold: 20,
            },
          ],
        }),
      )
    }
    return Promise.resolve(Response.json([]))
  })

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/catalog?tab=health")
  render(<AppRouter />)

  expect(await screen.findByText("售价不高于成本（毛利倒挂）")).toBeInTheDocument()
  expect(screen.getByText("+42 件")).toBeInTheDocument()
  expect(screen.getByText("3.5 天")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: "去入库" }))
  expect(await screen.findByText("不可变库存流水")).toBeInTheDocument()
})
