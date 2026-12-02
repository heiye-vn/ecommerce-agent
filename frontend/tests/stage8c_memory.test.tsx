import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const session = {
  access_token: "stage8c-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

it("displays long-conversation sliding window memory summary banner, expands summary, and shows badge in history drawer", async () => {
  const memorySummary = {
    summary_text: "- 运营：查一下 SKU-001 最近 7 天销量\n- Agent：SKU-001 近 7 天共售出 120 件。",
    summarized_message_count: 4,
    window_size: 6,
    key_entities: ["SKU-001", "ORD-20261111-01"],
    estimated_tokens_saved: 128,
    updated_at: "2026-12-01T10:15:00+08:00",
  }
  const sessionList = [
    {
      id: 901,
      shop_id: 19,
      title: "长对话多轮排期咨询",
      message_count: 10,
      last_kind: "sales",
      has_pending_plan: false,
      awaiting_follow_up: null,
      interrupted_workflows: 0,
      memory_summary: memorySummary,
      created_at: "2026-12-01T10:00:00+08:00",
      updated_at: "2026-12-01T10:15:00+08:00",
    },
  ]
  const sessionDetail = {
    id: 901,
    shop_id: 19,
    title: "长对话多轮排期咨询",
    has_pending_plan: false,
    awaiting_follow_up: null,
    interrupted_workflows: 0,
    memory_summary: memorySummary,
    created_at: "2026-12-01T10:00:00+08:00",
    updated_at: "2026-12-01T10:15:00+08:00",
    messages: [
      { id: 1, role: "user", content: "查一下 SKU-001 最近 7 天销量", created_at: "2026-12-01T10:00:00+08:00", answer: null },
      {
        id: 2,
        role: "assistant",
        content: "SKU-001 在当前店铺最近 7 个完整自然日共售出 120 件。",
        created_at: "2026-12-01T10:00:02+08:00",
        answer: {
          kind: "sales",
          message: "SKU-001 在当前店铺最近 7 个完整自然日共售出 120 件。",
          session_id: 901,
          task_id: 301,
          tool_calls: 1,
          memory_summary: memorySummary,
          sales: {
            sku_code: "SKU-001",
            units_sold: 120,
            paid_orders: 7,
            start_date: "2026-11-14",
            end_date: "2026-11-21",
            timezone: "Asia/Shanghai",
          },
        },
      },
    ],
  }

  const request = vi.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith("/api/auth/refresh")) return Promise.resolve(Response.json(session))
    if (url.endsWith("/agent/sessions/901")) return Promise.resolve(Response.json(sessionDetail))
    if (url.includes("/agent/sessions?limit=")) return Promise.resolve(Response.json(sessionList))
    return Promise.resolve(Response.json({ detail: "not found" }, { status: 404 }))
  })

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/?session=901")
  render(<AppRouter />)

  expect(await screen.findByText("长对话记忆压缩")).toBeInTheDocument()
  expect(screen.getByText(/已压缩 4 条早期消息 · 保留最近 6 条原文 · 省约 128 tokens/)).toBeInTheDocument()
  expect(screen.getByText("ORD-20261111-01")).toBeInTheDocument()

  const toggleBtn = screen.getByRole("button", { name: "展开记忆摘要" })
  fireEvent.click(toggleBtn)
  expect(await screen.findByText(/Agent：SKU-001 近 7 天共售出 120 件/)).toBeInTheDocument()

  // 打开历史会话抽屉确认已压缩徽标
  const historyBtn = screen.getByRole("button", { name: /历史会话/ })
  fireEvent.click(historyBtn)
  expect(await screen.findByText(/10 条消息 · 已压缩 4 条/)).toBeInTheDocument()
})
