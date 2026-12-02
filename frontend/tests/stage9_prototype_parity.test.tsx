import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const adminSession = {
  access_token: "stage9-token",
  is_org_admin: true,
  sandbox_mode: true,
  business_date: "2026-11-21",
  user: { id: 1, username: "admin.demo", name: "沙箱管理员" },
  shops: [
    {
      id: 19,
      organization_id: 1,
      name: "轻食旗舰店",
      timezone: "Asia/Shanghai",
      roles: ["admin", "operator"],
      unread_notifications: 3,
      pending_approvals: 4,
    },
    {
      id: 27,
      organization_id: 1,
      name: "茶饮专营店",
      timezone: "Asia/Shanghai",
      roles: ["admin", "operator"],
      unread_notifications: 0,
      pending_approvals: 0,
    },
  ],
}

function stubRouterFetch(
  routes: (url: string, init?: RequestInit) => Response | Promise<Response> | null,
  sessionPayload = adminSession,
) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString()
    if (url.endsWith("/api/auth/refresh")) {
      return Response.json(sessionPayload)
    }
    const matched = await routes(url, init)
    if (matched) return matched
    return new Response(JSON.stringify({ message: `Unmocked URL: ${url}` }), {
      status: 404,
      headers: { "Content-Type": "application/json" },
    })
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

describe("Stage 9 原型全缺口补齐", () => {
  it("renders sidebar approval & notification badges and executes global Cmd+K search", async () => {
    const fetchMock = stubRouterFetch(url => {
      if (url.includes("/api/shops/19/search")) {
        return Response.json({
          query: "SKU-001",
          items: [
            {
              kind: "sku",
              id: 101,
              code: "SKU-001",
              title: "轻食谷物礼盒",
              subtitle: "SKU-001 · 健康轻食 · ¥199.00",
              status: "active",
              path: "/catalog/101",
            },
          ],
        })
      }
      if (url.endsWith("/api/shops/19/catalog")) {
        return Response.json([])
      }
      if (url.includes("/api/shops/19/catalog/101")) {
        return Response.json({
          sku_id: 101,
          product_id: 11,
          spu_code: "SPU-001",
          sku_code: "SKU-001",
          product_name: "轻食谷物礼盒",
          category: "健康轻食",
          spec: "500g/盒",
          status: "active",
          cost: "119.00",
          current_price: "199.00",
          available_qty: 300,
          reserved_qty: 12,
          shop_id: 19,
          shop_name: "轻食旗舰店",
          timezone: "Asia/Shanghai",
          sales_7d_units: 120,
          sales_start_date: "2026-11-14",
          sales_end_date: "2026-11-21",
          checks: [{ title: "毛利检查", detail: "毛利 40.2% 正常", ok: true }],
          promotions: [],
        })
      }
      return null
    })

    window.history.replaceState(null, "", "/catalog")
    render(<AppRouter />)

    // 侧栏审批角标 4 与顶栏未读角标 3
    expect(await screen.findByText("4")).toBeInTheDocument()
    expect(screen.getByText("3")).toBeInTheDocument()

    // 打开 ⌘K 全局搜索弹窗
    fireEvent.click(screen.getByRole("button", { name: "全局快捷搜索" }))
    const searchInput = await screen.findByLabelText("全局搜索关键词")
    fireEvent.change(searchInput, { target: { value: "SKU-001" } })

    expect(await screen.findByText("轻食谷物礼盒")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/shops/19/search?q=SKU-001"),
      expect.anything(),
    )

    fireEvent.click(screen.getByText("轻食谷物礼盒"))
    expect(await screen.findByRole("heading", { name: "商品详情" })).toBeInTheDocument()
  })

  it("displays catalog detail and saves profile edits on /catalog/:skuId/edit", async () => {
    let updatedName = "轻食谷物礼盒"
    const fetchMock = stubRouterFetch((url, init) => {
      if (url.endsWith("/api/shops/19/catalog/101") && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body ?? "{}"))
        updatedName = body.product_name
        return Response.json({
          sku_id: 101,
          product_id: 11,
          spu_code: "SPU-001",
          sku_code: "SKU-001",
          product_name: updatedName,
          category: body.category,
          spec: body.spec,
          status: body.status,
          cost: "119.00",
          current_price: "199.00",
          available_qty: 300,
          reserved_qty: 12,
          shop_id: 19,
          shop_name: "轻食旗舰店",
          timezone: "Asia/Shanghai",
          sales_7d_units: 120,
          checks: [{ title: "资料完整性", detail: "商品分类与规格已填写完整", ok: true }],
          promotions: [],
        })
      }
      if (url.endsWith("/api/shops/19/catalog/101")) {
        return Response.json({
          sku_id: 101,
          product_id: 11,
          spu_code: "SPU-001",
          sku_code: "SKU-001",
          product_name: updatedName,
          category: "健康轻食",
          spec: "500g/盒",
          status: "active",
          cost: "119.00",
          current_price: "199.00",
          available_qty: 300,
          reserved_qty: 12,
          shop_id: 19,
          shop_name: "轻食旗舰店",
          timezone: "Asia/Shanghai",
          sales_7d_units: 120,
          checks: [{ title: "资料完整性", detail: "商品分类与规格已填写完整", ok: true }],
          promotions: [],
        })
      }
      return null
    })

    window.history.replaceState(null, "", "/catalog/101")
    render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "商品详情" })).toBeInTheDocument()
    expect(await screen.findByText("资料完整性")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "编辑商品资料" }))
    expect(await screen.findByRole("heading", { name: "编辑商品资料" })).toBeInTheDocument()

    const nameInput = screen.getByLabelText("SPU 商品名称")
    fireEvent.change(nameInput, { target: { value: "轻食谷物礼盒 Pro" } })
    fireEvent.click(screen.getByRole("button", { name: "保存商品资料" }))

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/shops/19/catalog/101",
        expect.objectContaining({ method: "PATCH" }),
      )
    })
  })

  it("renders /promotions/new dual-column draft page with live preview check and saves draft", async () => {
    const fetchMock = stubRouterFetch(url => {
      if (url.endsWith("/api/shops/19/catalog")) {
        return Response.json([
          {
            sku_id: 101,
            product_id: 11,
            spu_code: "SPU-001",
            sku_code: "SKU-001",
            product_name: "轻食谷物礼盒",
            category: "健康轻食",
            spec: "500g/盒",
            status: "active",
            cost: "119.00",
            current_price: "199.00",
            available_qty: 300,
            reserved_qty: 0,
          },
        ])
      }
      if (url.endsWith("/api/shops/19/promotions/preview-check")) {
        return Response.json({
          sku_code: "SKU-001",
          product_name: "轻食谷物礼盒",
          sku_status: "active",
          current_price: "199.00",
          cost_price: "119.00",
          promotion_price: "159.20",
          available_qty: 300,
          minimum_qty: 100,
          conflict_count: 0,
          conflict_promotion_nos: [],
          timezone: "Asia/Shanghai",
          eligible: true,
          below_cost: false,
          block_reasons: [],
          risk_warnings: [],
        })
      }
      if (url.endsWith("/api/shops/19/promotions/draft")) {
        return Response.json({ id: 88, promotion_no: "PRM-20261121-88", status: "draft" })
      }
      if (url.endsWith("/api/shops/19/promotions/88")) {
        return Response.json({
          id: 88,
          promotion_no: "PRM-20261121-88",
          name: "双十一预热草案",
          version: 1,
          status: "draft",
          sku_code: "SKU-001",
          product_name: "轻食谷物礼盒",
          original_price: "199.00",
          cost_price: "119.00",
          discount: "8",
          promotion_price: "159.20",
          below_cost: false,
          starts_at: "2026-11-22T00:00:00+08:00",
          ends_at: "2026-11-25T00:00:00+08:00",
          duration_days: 3,
          minimum_qty: 100,
          timezone: "Asia/Shanghai",
          created_by: 1,
          creator_name: "沙箱管理员",
          latest_approval_id: null,
          latest_approval_no: null,
          latest_approval_status: null,
          failure_reason: null,
          conflict_promotion_no: null,
          created_at: "2026-11-21T02:00:00Z",
          updated_at: "2026-11-21T02:00:00Z",
          item: {
            sku_id: 101,
            sku_code: "SKU-001",
            product_name: "轻食谷物礼盒",
            original_price: "199.00",
            cost_price: "119.00",
            discount: "8",
            discount_rate: "0.8000",
            promotion_price: "159.20",
            below_cost: false,
          },
          approvals: [],
          audit_logs: [],
        })
      }
      return null
    })

    window.history.replaceState(null, "", "/promotions/new")
    render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "新建促销草案" })).toBeInTheDocument()
    expect(await screen.findByText("¥159.20")).toBeInTheDocument()
    expect(screen.getByText("校验通过")).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText("活动名称"), { target: { value: "双十一预热草案" } })
    fireEvent.click(screen.getByRole("button", { name: "保存草案" }))

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/shops/19/promotions/draft",
        expect.objectContaining({ method: "POST" }),
      )
    })
  })

  it("shows modify/cancel plan buttons and quick switch-back button on Agent workspace", async () => {
    stubRouterFetch(url => {
      if (url.includes("/agent/query")) {
        return Response.json({
          kind: "promotion_preview",
          message: "已生成 SKU-001 促销方案预览。",
          session_id: 71,
          task_id: 301,
          tool_calls: 1,
          promotion: {
            name: "冬季暖饮专场",
            sku_code: "SKU-001",
            product_name: "轻食谷物礼盒",
            original_price: "199.00",
            cost_price: "119.00",
            discount: "8",
            promotion_price: "159.20",
            below_cost: false,
            available_qty: 300,
            minimum_qty: 100,
            starts_at: "2026-11-22T00:00:00+08:00",
            ends_at: "2026-11-25T00:00:00+08:00",
            duration_days: 3,
            timezone: "Asia/Shanghai",
            conflict_check: "clear",
            can_confirm: true,
            block_reasons: [],
            risk_warnings: [],
            plan_key: "plan-stage9-01",
          },
        })
      }
      return null
    })

    window.history.replaceState(null, "", "/")
    render(<AppRouter />)

    const input = await screen.findByRole("textbox", { name: "输入查数问题" })
    fireEvent.change(input, { target: { value: "帮我给 SKU-001 设置 8 折促销" } })
    fireEvent.click(screen.getByRole("button", { name: "发送" }))

    expect(await screen.findByRole("button", { name: "修改方案" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "取消方案" })).toBeInTheDocument()

    // 切换店铺后展示“切回轻食旗舰店”一键按钮
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "切换店铺" }))
    fireEvent.click(await screen.findByRole("option", { name: "茶饮专营店" }))
    expect(await screen.findByRole("button", { name: "切回轻食旗舰店" })).toBeInTheDocument()
  })

  it("renders orders stats strip + events timeline and analytics daily date + avg daily stock", async () => {
    stubRouterFetch(url => {
      if (url.endsWith("/api/shops/19/orders")) {
        return Response.json([
          {
            id: 501,
            order_no: "ORD-20261121-01",
            status: "paid",
            fulfillment_status: "shipped",
            aftersales_status: "none",
            exception_type: "address_pending",
            exception_note: "收件电话待核实",
            paid_amount: "199.00",
            refunded_amount: "0.00",
            in_flight_refund_amount: "0.00",
            paid_at: "2026-11-21T03:00:00Z",
            created_at: "2026-11-21T02:55:00Z",
            sku_codes: ["SKU-001"],
            quantity: 1,
          },
        ])
      }
      if (url.endsWith("/api/shops/19/orders/501")) {
        return Response.json({
          id: 501,
          order_no: "ORD-20261121-01",
          status: "paid",
          fulfillment_status: "shipped",
          aftersales_status: "none",
          paid_amount: "199.00",
          refunded_amount: "0.00",
          in_flight_refund_amount: "0.00",
          paid_at: "2026-11-21T03:00:00Z",
          created_at: "2026-11-21T02:55:00Z",
          sku_codes: ["SKU-001"],
          quantity: 1,
          items: [
            {
              id: 1,
              sku_code: "SKU-001",
              product_name: "轻食谷物礼盒",
              quantity: 1,
              unit_price: "199.00",
              paid_amount: "199.00",
            },
          ],
          refundable_amount: "199.00",
          can_refund: true,
          refunds: [],
          events: [
            {
              title: "订单支付成功",
              detail: "实付 ¥199.00",
              status: "done",
              created_at: "2026-11-21T03:00:00Z",
            },
          ],
        })
      }
      if (url.includes("/api/shops/19/analytics/overview")) {
        return Response.json({
          shop_id: 19,
          shop_name: "轻食旗舰店",
          timezone: "Asia/Shanghai",
          days: 7,
          start_date: "2026-11-14",
          end_date: "2026-11-21",
          prev_start_date: "2026-11-07",
          prev_end_date: "2026-11-14",
          paid_gmv: "20000.00",
          prev_paid_gmv: "18000.00",
          gmv_change_pct: "11.1",
          paid_orders: 100,
          prev_paid_orders: 90,
          avg_order_value: "200.00",
          prev_avg_order_value: "200.00",
          refunded_orders: 2,
          refund_rate: "1.99",
          prev_refund_rate: "2.00",
          trend: [{ date_label: "11/21", date_value: "2026-11-21", paid_gmv: "3200.00", paid_orders: 16 }],
          sku_ranking: [],
          methodology: "示例口径",
        })
      }
      if (url.includes("/api/shops/19/analytics/daily-report")) {
        return Response.json({
          shop_id: 19,
          shop_name: "轻食旗舰店",
          metrics: {
            report_date: "2026-11-20",
            prev_date: "2026-11-19",
            timezone: "Asia/Shanghai",
            paid_gmv: "3200.00",
            prev_paid_gmv: "3000.00",
            gmv_delta: "200.00",
            gmv_change_pct: "5.2",
            paid_orders: 16,
            avg_order_value: "200.00",
            refunded_orders: 0,
            refunded_amount: "0.00",
            refund_rate: "0.00",
          },
          headline: "2026-11-20 日报摘要",
          facts: ["支付额 ¥3,200.00"],
          analysis_boundary: "仅陈述实时统计结果。",
          recommendations: [],
          methodology: "自然日汇总",
        })
      }
      if (url.includes("/api/shops/19/analytics/inventory-turnover")) {
        return Response.json({
          shop_id: 19,
          shop_name: "轻食旗舰店",
          timezone: "Asia/Shanghai",
          days: 7,
          start_date: "2026-11-14",
          end_date: "2026-11-21",
          total_units_sold: 42,
          total_available_qty: 18,
          total_avg_daily_available_qty: 24,
          overall_turnover_rate: "2.33",
          low_stock_count: 1,
          low_stock_threshold: 30,
          items: [
            {
              sku_code: "SKU-005",
              product_name: "硅胶杯盖",
              category: "配件",
              units_sold: 42,
              available_qty: 18,
              avg_daily_available_qty: 24,
              reserved_qty: 2,
              turnover_rate: "2.33",
              low_stock: true,
              low_stock_threshold: 30,
            },
          ],
          anomalies: [],
          methodology: "周转口径",
        })
      }
      return null
    })

    window.history.replaceState(null, "", "/orders")
    render(<AppRouter />)

    expect(await screen.findByRole("combobox", { name: "售后状态" })).toBeInTheDocument()
    expect(await screen.findByText("ORD-20261121-01")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("link", { name: "查看详情" }))
    expect(await screen.findByRole("heading", { name: "事件" })).toBeInTheDocument()
    expect(screen.getByText("订单支付成功")).toBeInTheDocument()

    // 验证经营分析新增日报日期、用 Agent 查数、日均可售库存列
    cleanup()
    window.history.replaceState(null, "", "/analytics")
    render(<AppRouter />)
    fireEvent.click(await screen.findByRole("button", { name: "查看经营日报" }))
    expect(await screen.findByLabelText("日报日期")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "用 Agent 查数" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "库存周转与异常" }))
    expect(await screen.findByText("日均可售库存")).toBeInTheDocument()
    expect(screen.getByText("24 件")).toBeInTheDocument()
  })

  it("renders tasks current_stage + manual note modal, permissions org details, sandbox samples modal, and audit flat call detail", async () => {
    const fetchMock = stubRouterFetch((url, init) => {
      if (url.includes("/api/shops/19/jobs?") || url.endsWith("/api/shops/19/jobs")) {
        return Response.json([
          {
            id: 901,
            job_no: "JOB-0901",
            job_type: "promotion_schedule",
            status: "dead_lettered",
            current_stage: "已进入死信，等待人工复核",
            resource_type: "promotion",
            resource_id: 10,
            resource_no: "PRM-10",
            resource_name: "冬季暖饮专场",
            resource_version: 1,
            attempts: 3,
            max_attempts: 3,
            available_at: "2026-11-21T02:00:00Z",
            last_error: "活动商品可用库存不足",
            created_at: "2026-11-21T01:00:00Z",
            updated_at: "2026-11-21T02:00:00Z",
          },
        ])
      }
      if (url.endsWith("/api/shops/19/jobs/901/notes") && init?.method === "POST") {
        const body = JSON.parse(String(init.body ?? "{}"))
        return Response.json({
          id: 901,
          job_no: "JOB-0901",
          job_type: "promotion_schedule",
          status: "dead_lettered",
          current_stage: "已进入死信，等待人工复核",
          resource_type: "promotion",
          resource_id: 10,
          resource_no: "PRM-10",
          resource_name: "冬季暖饮专场",
          resource_version: 1,
          attempts: 3,
          max_attempts: 3,
          available_at: "2026-11-21T02:00:00Z",
          last_error: "活动商品可用库存不足",
          created_at: "2026-11-21T01:00:00Z",
          updated_at: "2026-11-21T02:00:00Z",
          idempotency_key: "idem-901",
          trace_id: "tr-901",
          payload: {},
          can_retry: false,
          audit_logs: [],
          tool_calls: [],
          state_diff: [{ label: "库存数量", snapshot_value: "120", actual_value: "18" }],
          manual_notes: [
            {
              id: 1,
              action: "job.note_added",
              actor_id: 1,
              actor_name: "沙箱管理员",
              metadata_json: { note: body.note },
              created_at: "2026-11-21T03:00:00Z",
            },
          ],
        })
      }
      if (url.endsWith("/api/shops/19/jobs/901")) {
        return Response.json({
          id: 901,
          job_no: "JOB-0901",
          job_type: "promotion_schedule",
          status: "dead_lettered",
          current_stage: "已进入死信，等待人工复核",
          resource_type: "promotion",
          resource_id: 10,
          resource_no: "PRM-10",
          resource_name: "冬季暖饮专场",
          resource_version: 1,
          attempts: 3,
          max_attempts: 3,
          available_at: "2026-11-21T02:00:00Z",
          last_error: "活动商品可用库存不足",
          created_at: "2026-11-21T01:00:00Z",
          updated_at: "2026-11-21T02:00:00Z",
          idempotency_key: "idem-901",
          trace_id: "tr-901",
          payload: {},
          can_retry: false,
          audit_logs: [],
          tool_calls: [],
          state_diff: [{ label: "库存数量", snapshot_value: "120", actual_value: "18" }],
          manual_notes: [],
        })
      }
      if (url.endsWith("/api/sandbox/status")) {
        return Response.json({
          sandbox_mode: true,
          environment_label: "本地业务沙箱",
          business_date: "2026-11-21",
          default_business_date: "2026-11-21",
          timezone: "Asia/Shanghai",
          stats: {
            shops: 2,
            skus: 20,
            orders: 14,
            promotions: 4,
            approvals: 2,
            jobs: 3,
            knowledge_docs: 6,
          },
          fault_rules: [],
          recent_operations: [],
        })
      }
      if (url.includes("/api/shops/19/agent/calls/tool-9")) {
        return Response.json({
          call_id: "tool-9",
          task_id: 301,
          task_no: "T-301",
          call_type: "tool",
          purpose: "库存与周转查询",
          target: "SKU-005",
          status: "failed",
          duration_ms: 42,
          error: "模拟接口超时",
          summary: "模拟接口超时",
          trace_id: "tr-call-9",
          created_at: "2026-11-21T03:00:00Z",
          shop_name: "轻食旗舰店",
          actor_name: "沙箱管理员",
          task_type: "sales_query",
          task_status: "failed",
          user_message: "查一下 SKU-005 库存",
          llm_provider: "dashscope",
          model_name: "qwen3-max",
          impact_steps: [
            { title: "意图识别", detail: "已识别 SKU-005", status: "done" },
            { title: "工具调用执行", detail: "模拟接口超时", status: "failed" },
          ],
          advice: "请排查沙箱故障注入规则。",
        })
      }
      if (url.endsWith("/api/org/shops")) {
        return Response.json({
          organization_id: 1,
          organization_code: "ORG-001",
          organization_name: "轻食零售组织",
          organization_status: "active",
          items: [
            {
              id: 19,
              shop_code: "SHOP-019",
              name: "轻食旗舰店",
              platform: "sandbox",
              timezone: "Asia/Shanghai",
              status: "active",
              member_count: 3,
              sku_count: 20,
            },
          ],
        })
      }
      if (url.endsWith("/api/org/members")) {
        return Response.json({
          organization_id: 1,
          organization_name: "轻食零售组织",
          items: [
            {
              user_id: 2,
              username: "ops.demo",
              name: "沙箱运营",
              status: "active",
              primary_role: "operator",
              role_label: "运营专员",
              scope_type: "shops",
              scope_summary: "轻食旗舰店",
              shop_ids: [19],
              scopes: [{ shop_id: 19, shop_name: "轻食旗舰店", role: "operator" }],
              capabilities: ["商品运营"],
              data_boundary: "仅限授权店铺",
              forbidden_actions: ["审批"],
            },
          ],
        })
      }
      if (url.includes("/api/shops/19/notifications")) {
        return Response.json({
          unread_count: 1,
          items: [
            {
              id: 77,
              category: "inventory",
              title: "SKU-005 低库存预警",
              content: "可售库存低于 30 件",
              resource_type: "sku",
              resource_id: 105,
              is_read: false,
              created_at: "2026-11-21T03:00:00Z",
            },
          ],
        })
      }
      return null
    })

    // 1) 任务列表与死信处理意见
    window.history.replaceState(null, "", "/tasks")
    render(<AppRouter />)
    expect(await screen.findByText("当前阶段")).toBeInTheDocument()
    expect(await screen.findByText("已进入死信，等待人工复核")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("link", { name: "处理任务" }))
    const noteBtn = await screen.findByRole("button", { name: "记录处理意见" })
    expect(screen.getByText("库存数量")).toBeInTheDocument()
    fireEvent.click(noteBtn)
    const noteBox = await screen.findByLabelText("人工处理意见")
    fireEvent.change(noteBox, { target: { value: "已通知仓储补货" } })
    fireEvent.click(screen.getByRole("button", { name: "保存处理意见" }))
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/shops/19/jobs/901/notes",
        expect.objectContaining({ method: "POST" }),
      )
    })

    // 2) 审计平铺单次调用详情页
    cleanup()
    window.history.replaceState(null, "", "/audit/calls/tool-9")
    render(<AppRouter />)
    expect(await screen.findByRole("heading", { name: "工具与模型调用失败" })).toBeInTheDocument()
    expect(screen.getByText("请排查沙箱故障注入规则。")).toBeInTheDocument()

    // 3) 权限组织/店铺编码详情
    cleanup()
    window.history.replaceState(null, "", "/permissions")
    render(<AppRouter />)
    const tabs = await screen.findAllByRole("tab", { name: "组织与店铺" })
    fireEvent.click(tabs[tabs.length - 1])
    expect(await screen.findByText("ORG-001")).toBeInTheDocument()
    expect(screen.getByText("SHOP-019")).toBeInTheDocument()

    // 4) 通知中心 inventory 跳转与沙箱预置样例弹窗
    cleanup()
    window.history.replaceState(null, "", "/notifications")
    render(<AppRouter />)
    expect(await screen.findByRole("link", { name: "查看库存" })).toBeInTheDocument()

    cleanup()
    window.history.replaceState(null, "", "/sandbox")
    render(<AppRouter />)
    fireEvent.click(await screen.findByRole("button", { name: "查看预置样例" }))
    expect(await screen.findByText("沙箱预置演示样例")).toBeInTheDocument()
    expect(screen.getByText(/硅胶杯盖/)).toBeInTheDocument()
  })
})
