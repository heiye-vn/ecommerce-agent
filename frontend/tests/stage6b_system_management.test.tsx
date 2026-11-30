import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const adminSession = {
  access_token: "stage6b-admin-token",
  user: { id: 9, username: "admin.demo", name: "陈管理员" },
  shops: [
    { id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["admin"] },
    { id: 27, organization_id: 1, name: "茶饮专营店", timezone: "Asia/Shanghai", roles: ["admin"] },
  ],
  is_org_admin: true,
  sandbox_mode: true,
  business_date: "2026-11-21",
}

const operatorSession = {
  access_token: "stage6b-ops-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
  is_org_admin: false,
  sandbox_mode: true,
  business_date: "2026-11-21",
}

const baseMembers = [
  {
    user_id: 9,
    username: "admin.demo",
    name: "陈管理员",
    status: "active",
    primary_role: "admin",
    role_label: "组织管理员",
    scope_type: "org",
    scope_summary: "组织级 · 全部店铺",
    shop_ids: [],
    scopes: [{ shop_id: null, shop_name: "组织级 · 全部店铺", role: "admin" }],
    capabilities: ["管理组织成员、固定角色与店铺授权"],
    data_boundary: "未指定店铺代表组织级权限，可覆盖旗下全部活跃店铺",
    forbidden_actions: ["不可自审本人提交的高风险审批单"],
  },
  {
    user_id: 1,
    username: "ops.demo",
    name: "沙箱运营",
    status: "active",
    primary_role: "operator",
    role_label: "店铺运营",
    scope_type: "shops",
    scope_summary: "轻食旗舰店",
    shop_ids: [19],
    scopes: [{ shop_id: 19, shop_name: "轻食旗舰店", role: "operator" }],
    capabilities: ["使用运营 Agent 查数、生成促销/调价/退款方案"],
    data_boundary: "仅限已授权店铺内的商品、订单、促销与任务",
    forbidden_actions: ["不可批准或驳回任何审批单"],
  },
]

const baseShops = [
  { id: 19, name: "轻食旗舰店", platform: "sandbox", timezone: "Asia/Shanghai", status: "active", member_count: 2, sku_count: 6 },
  { id: 27, name: "茶饮专营店", platform: "sandbox", timezone: "Asia/Shanghai", status: "active", member_count: 1, sku_count: 1 },
]

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

describe("阶段 6B 系统管理三页面与权限边界", () => {
  it("renders permissions page, switches to org shops tab, and creates a new member", async () => {
    let members = [...baseMembers]
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = (init?.method ?? "GET").toUpperCase()
      if (url.endsWith("/api/auth/refresh")) {
        return Promise.resolve(Response.json(adminSession))
      }
      if (url.includes("/api/org/members") && method === "GET") {
        return Promise.resolve(Response.json({ organization_id: 1, organization_name: "轻食零售组织", items: members }))
      }
      if (url.includes("/api/org/shops") && method === "GET") {
        return Promise.resolve(Response.json({ organization_id: 1, organization_name: "轻食零售组织", items: baseShops }))
      }
      if (url.endsWith("/api/org/members") && method === "POST") {
        const created = {
          user_id: 15,
          username: "ops.li",
          name: "李客服",
          status: "active",
          primary_role: "operator",
          role_label: "店铺运营",
          scope_type: "shops",
          scope_summary: "轻食旗舰店",
          shop_ids: [19],
          scopes: [{ shop_id: 19, shop_name: "轻食旗舰店", role: "operator" }],
          capabilities: ["使用运营 Agent 查数"],
          data_boundary: "仅限已授权店铺",
          forbidden_actions: ["不可批准审批单"],
        }
        members = [...members, created]
        return Promise.resolve(Response.json(created))
      }
      return Promise.resolve(new Response(null, { status: 404 }))
    })
    vi.stubGlobal("fetch", fetchMock)
    window.history.replaceState(null, "", "/permissions")
    render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "用户与店铺权限" })).toBeInTheDocument()
    expect(await screen.findByText("admin.demo")).toBeInTheDocument()
    expect(screen.getByRole("complementary", { name: "成员权限详情" })).toHaveTextContent("未指定店铺代表组织级权限")

    fireEvent.click(screen.getByRole("button", { name: /新增成员/ }))
    const dialog = await screen.findByRole("dialog")
    fireEvent.change(within(dialog).getByLabelText("登录账号"), { target: { value: "ops.li" } })
    fireEvent.change(within(dialog).getByLabelText("成员姓名"), { target: { value: "李客服" } })
    fireEvent.change(within(dialog).getByLabelText("初始密码（至少 8 位）"), { target: { value: "member-pass-123" } })
    fireEvent.click(within(dialog).getByRole("button", { name: /确认创建/ }))

    expect(await screen.findByText("ops.li")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("tab", { name: "组织与店铺" }))
    expect(await screen.findByText("茶饮专营店")).toBeInTheDocument()
  })

  it("renders audit logs with before/after diff and switches to agent traces tab", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith("/api/auth/refresh")) {
        return Promise.resolve(Response.json(adminSession))
      }
      if (url.includes("/audit-logs")) {
        return Promise.resolve(
          Response.json({
            total: 1,
            items: [
              {
                id: 501,
                action: "promotion.scheduled",
                resource_type: "promotion",
                resource_id: 12,
                actor_id: 2,
                actor_name: "沙箱审批员",
                shop_id: 19,
                shop_name: "轻食旗舰店",
                trace_id: "tr-stage6b-001",
                before_json: { status: "approved" },
                after_json: { status: "scheduled" },
                metadata_json: {},
                created_at: "2026-11-21T10:30:12Z",
              },
            ],
          }),
        )
      }
      if (url.includes("/agent/traces")) {
        return Promise.resolve(
          Response.json({
            total: 1,
            items: [
              {
                task_id: 1024,
                session_id: 88,
                task_no: "T-1024",
                task_type: "analytics_research",
                status: "analytics_report",
                actor_id: 1,
                actor_name: "沙箱运营",
                llm_provider: "dashscope",
                model_name: "deepseek-v4.1-flash-1017",
                trace_id: "tr-stage6b-001",
                user_message: "帮我盘一下库存周转慢的商品",
                total_duration_ms: 48,
                tool_calls: [
                  {
                    id: 7,
                    tool_name: "get_inventory_turnover",
                    status: "succeeded",
                    duration_ms: 48,
                    error: null,
                    response_summary: { sku_count: 6 },
                    created_at: "2026-11-21T10:21:06Z",
                  },
                ],
                created_at: "2026-11-21T10:21:06Z",
              },
            ],
          }),
        )
      }
      return Promise.resolve(new Response(null, { status: 404 }))
    })
    vi.stubGlobal("fetch", fetchMock)
    window.history.replaceState(null, "", "/audit")
    render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "审计与调用记录" })).toBeInTheDocument()
    const auditAside = screen.getByRole("complementary", { name: "审计事件详情" })
    expect(await within(auditAside).findByText("promotion.scheduled")).toBeInTheDocument()
    expect(screen.getByText(/"status": "scheduled"/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("tab", { name: "工具与模型调用" }))
    const traceAside = await screen.findByRole("complementary", { name: "调用摘要" })
    expect(await within(traceAside).findByText("T-1024")).toBeInTheDocument()
    expect(traceAside).toHaveTextContent("get_inventory_turnover")
  })

  it("allows org admin to advance sandbox clock and inject fault, while blocking operators cleanly", async () => {
    let businessDate = "2026-11-21"
    const rules: Array<Record<string, unknown>> = []
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = (init?.method ?? "GET").toUpperCase()
      if (url.endsWith("/api/auth/refresh")) {
        return Promise.resolve(Response.json(adminSession))
      }
      if (url.endsWith("/api/sandbox/status")) {
        return Promise.resolve(
          Response.json({
            sandbox_mode: true,
            environment_label: "本地业务沙箱",
            business_date: businessDate,
            default_business_date: "2026-11-21",
            timezone: "Asia/Shanghai",
            stats: { shops: 2, skus: 7, orders: 24, promotions: 3, approvals: 1, jobs: 2, knowledge_docs: 5 },
            fault_rules: rules,
            recent_operations: [],
          }),
        )
      }
      if (url.endsWith("/api/sandbox/clock") && method === "POST") {
        businessDate = "2026-11-22"
        return Promise.resolve(
          Response.json({
            sandbox_mode: true,
            environment_label: "本地业务沙箱",
            business_date: businessDate,
            default_business_date: "2026-11-21",
            timezone: "Asia/Shanghai",
            stats: { shops: 2, skus: 7, orders: 24, promotions: 3, approvals: 1, jobs: 2, knowledge_docs: 5 },
            fault_rules: rules,
            recent_operations: [
              { id: 1, action: "sandbox.clock.updated", actor_name: "陈管理员", summary: "业务日期调整为 2026-11-22", created_at: "2026-11-21T10:00:00Z" },
            ],
          }),
        )
      }
      if (url.endsWith("/api/sandbox/faults") && method === "POST") {
        const created = {
          id: 99,
          shop_id: null,
          scenario: "worker_transient_error",
          target_job_no: null,
          target_resource_type: null,
          remaining_hits: 3,
          enabled: true,
          created_at: "2026-11-21T10:05:00Z",
          updated_at: "2026-11-21T10:05:00Z",
        }
        rules.push(created)
        return Promise.resolve(Response.json(created))
      }
      return Promise.resolve(new Response(null, { status: 404 }))
    })
    vi.stubGlobal("fetch", fetchMock)
    window.history.replaceState(null, "", "/sandbox")
    const view = render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "沙箱管理" })).toBeInTheDocument()
    const sidebarCard = screen.getByRole("complementary", { name: "本地业务沙箱状态" })
    expect(sidebarCard).toHaveTextContent("2026-11-21")

    fireEvent.click(screen.getByRole("button", { name: "推进 1 天" }))
    await waitFor(() => {
      expect(screen.getByRole("complementary", { name: "本地业务沙箱状态" })).toHaveTextContent("2026-11-22")
    })

    fireEvent.click(screen.getByRole("button", { name: "运行模拟" }))
    expect(await screen.findByText("1 条生效中")).toBeInTheDocument()

    view.unmount()

    // 非管理员访问 /sandbox 渲染拒绝引导页且不显示侧栏沙箱菜单，也不调用 /api/sandbox/status
    const nonAdminFetch = vi.fn((input: RequestInfo | URL) => {
      if (String(input).endsWith("/api/auth/refresh")) {
        return Promise.resolve(Response.json(operatorSession))
      }
      return Promise.resolve(new Response(null, { status: 403 }))
    })
    vi.stubGlobal("fetch", nonAdminFetch)
    window.history.replaceState(null, "", "/sandbox")
    render(<AppRouter />)

    expect(await screen.findByRole("heading", { name: "无权访问沙箱管理" })).toBeInTheDocument()
    expect(screen.getByRole("alert")).toHaveTextContent("没有沙箱管理权限")
    expect(screen.queryByRole("link", { name: /沙箱管理/ })).not.toBeInTheDocument()
    expect(nonAdminFetch).toHaveBeenCalledTimes(1)
  })
})
