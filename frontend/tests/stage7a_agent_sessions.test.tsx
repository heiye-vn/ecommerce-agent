import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import RichMessage from "../src/components/RichMessage"
import AppRouter from "../src/router"

const session = {
  access_token: "stage7a-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

it("renders markdown headings, bold text, inline codes, lists safely without HTML injection", () => {
  const sample = [
    "### 核心结论",
    "**库存充裕**，建议重点关注 `SKU-001`。",
    "- 近 7 天售出 120 件",
    "- <script>alert(1)</script> 安全转义测试",
  ].join("\n")

  const { container } = render(<RichMessage text={sample} />)
  expect(container.querySelector("script")).toBeNull()
  expect(screen.getByText("核心结论")).toBeInTheDocument()
  expect(screen.getByText("库存充裕").tagName).toBe("STRONG")
  expect(screen.getByText("SKU-001").tagName).toBe("CODE")
  expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument()
})

it("opens history drawer, restores selected session, renames and deletes sessions", async () => {
  const sessionList = [
    {
      id: 301,
      shop_id: 19,
      title: "SKU-001 近 7 天销量",
      message_count: 2,
      last_kind: "sales",
      has_pending_plan: false,
      awaiting_follow_up: null,
      created_at: "2026-11-21T09:00:00+08:00",
      updated_at: "2026-11-21T09:05:00+08:00",
    },
  ]
  const sessionDetail = {
    id: 301,
    shop_id: 19,
    title: "SKU-001 近 7 天销量",
    has_pending_plan: false,
    awaiting_follow_up: null,
    created_at: "2026-11-21T09:00:00+08:00",
    updated_at: "2026-11-21T09:05:00+08:00",
    messages: [
      { id: 1, role: "user", content: "查一下 SKU-001 最近 7 天销量", created_at: "2026-11-21T09:00:00+08:00", answer: null },
      {
        id: 2,
        role: "assistant",
        content: "SKU-001 共售出 120 件。",
        created_at: "2026-11-21T09:00:02+08:00",
        answer: {
          kind: "sales",
          message: "SKU-001 共售出 120 件。",
          session_id: 301,
          task_id: 88,
          tool_calls: 1,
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

  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(session))
    .mockResolvedValueOnce(Response.json(sessionList))
    .mockResolvedValueOnce(
      Response.json({ ...sessionList[0], title: "重命名后的会话" }),
    )
    .mockResolvedValueOnce(Response.json(sessionDetail))
    .mockResolvedValueOnce(Response.json(sessionList))
    .mockResolvedValueOnce(Response.json({ deleted: true, session_id: 301 }))

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/")
  render(<AppRouter />)

  const historyBtn = await screen.findByRole("button", { name: /历史会话/ })
  // 普通首屏进入时不预拉会话列表
  expect(request).toHaveBeenCalledTimes(1)

  fireEvent.click(historyBtn)
  expect(await screen.findByText("SKU-001 近 7 天销量")).toBeInTheDocument()

  // 重命名
  fireEvent.click(screen.getByRole("button", { name: "重命名会话 SKU-001 近 7 天销量" }))
  fireEvent.change(screen.getByRole("textbox", { name: "编辑会话标题" }), {
    target: { value: "重命名后的会话" },
  })
  fireEvent.click(screen.getByRole("button", { name: "保存" }))
  expect(await screen.findByText("重命名后的会话")).toBeInTheDocument()

  // 切换恢复历史会话卡片与事实面板
  fireEvent.click(screen.getByText("重命名后的会话"))
  expect(await screen.findByText("120 件", { exact: true })).toBeInTheDocument()
  expect(window.location.search).toContain("session=301")

  // 再次打开抽屉并删除当前会话后自动清空画布
  fireEvent.click(screen.getByRole("button", { name: /历史会话/ }))
  const deleteBtn = await screen.findByRole("button", { name: "删除会话 SKU-001 近 7 天销量" })
  fireEvent.click(deleteBtn)
  expect(await screen.findByText("当前店铺暂无历史会话")).toBeInTheDocument()
  expect(window.location.search).not.toContain("session=301")
})

it("restores session automatically when entering with ?session=301", async () => {
  const sessionDetail = {
    id: 301,
    shop_id: 19,
    title: "URL 恢复会话",
    has_pending_plan: false,
    awaiting_follow_up: null,
    created_at: "2026-11-21T09:00:00+08:00",
    updated_at: "2026-11-21T09:05:00+08:00",
    messages: [
      { id: 1, role: "user", content: "查一下 SKU-001 最近 7 天销量", created_at: "2026-11-21T09:00:00+08:00", answer: null },
      {
        id: 2,
        role: "assistant",
        content: "**SKU-001** 在当前店铺近 7 天售出 120 件。",
        created_at: "2026-11-21T09:00:02+08:00",
        answer: {
          kind: "sales",
          message: "**SKU-001** 在当前店铺近 7 天售出 120 件。",
          session_id: 301,
          task_id: 88,
          tool_calls: 1,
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

  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(session))
    .mockResolvedValueOnce(Response.json(sessionDetail))
  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/?session=301")
  render(<AppRouter />)

  expect(await screen.findByText("120 件", { exact: true })).toBeInTheDocument()
  expect(screen.getByText("SKU-001").tagName).toBe("STRONG")
})
