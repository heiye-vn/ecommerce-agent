import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const session = {
  access_token: "stream-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

function buildSseResponse(frames: string[]) {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) {
        controller.enqueue(encoder.encode(frame))
      }
      controller.close()
    },
  })
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  })
}

function openAgent(response: Response) {
  const request = vi.fn().mockResolvedValueOnce(Response.json(session)).mockResolvedValueOnce(response)
  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/")
  render(<AppRouter />)
  return request
}

async function sendQuestion(question: string) {
  fireEvent.change(await screen.findByRole("textbox", { name: "输入查数问题" }), { target: { value: question } })
  fireEvent.click(screen.getByRole("button", { name: "发送" }))
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

it("renders SSE stream steps, deltas, and multi-step analytics_report card", async () => {
  const finalPayload = {
    kind: "analytics_report",
    message: "近 7 日支付 GMV ¥12,840.00，建议重点关注 SKU-002 周转。",
    session_id: 301,
    task_id: 401,
    tool_calls: 2,
    analytics_report: {
      headline: "近 7 日经营与库存周转分析",
      facts: [
        "近 7 日支付 GMV ¥12,840.00，成交 42 笔订单。",
        "SKU-002（低卡鸡胸肉肠）可售 99 件，周转率 0.12。",
      ],
      suggestions: ["可对周转偏慢商品优先评估适度折扣方案（需经人工审批）。"],
      methodology: "统计口径：按店铺当地自然日汇总已支付订单，未修改任何业务数据。",
      data_window: "11/14–11/21（近 7 日）",
      tools_used: ["get_inventory_turnover", "get_analytics_overview"],
      tool_traces: [
        {
          tool_name: "get_inventory_turnover",
          label: "库存周转与低库存预警",
          summary: "{\"sku_count\": 4}",
          duration_ms: 18,
          status: "succeeded",
        },
        {
          tool_name: "get_analytics_overview",
          label: "经营概览与销量排行",
          summary: "{\"paid_orders\": 42}",
          duration_ms: 12,
          status: "succeeded",
        },
      ],
      isolation_notice: "本分析仅基于本店只读数据库查询结果，严格区分数据事实与运营建议，未修改任何价格、库存、订单或提交审批。",
    },
  }

  const frames = [
    "event: step\ndata: {\"step\":\"context\",\"title\":\"确认店铺和请求上下文\",\"detail\":\"轻食旗舰店\",\"status\":\"done\"}\n\n",
    "event: step\ndata: {\"step\":\"recognize\",\"title\":\"识别运营意图与约束\",\"detail\":\"analytics_research\",\"status\":\"done\"}\n\n",
    "event: step\ndata: {\"step\":\"tool_call\",\"tool_name\":\"get_inventory_turnover\",\"title\":\"库存周转与低库存预警\",\"detail\":\"4 个 SKU\",\"status\":\"done\"}\n\n",
    "event: step\ndata: {\"step\":\"synthesize\",\"title\":\"组织回答与口径\",\"detail\":\"任务 T-401\",\"status\":\"done\"}\n\n",
    "event: delta\ndata: {\"text\":\"近 7 日支付 GMV \"}\n\n",
    "event: delta\ndata: {\"text\":\"¥12,840.00\"}\n\n",
    `event: final\ndata: ${JSON.stringify(finalPayload)}\n\n`,
  ]

  openAgent(buildSseResponse(frames))
  await sendQuestion("帮我盘一下库存周转慢的商品，顺便看看这周哪些 SKU 卖得最好")

  expect(await screen.findByText("多步只读分析")).toBeInTheDocument()
  expect(screen.getByText("近 7 日支付 GMV ¥12,840.00，成交 42 笔订单。")).toBeInTheDocument()
  expect(screen.getByText("可对周转偏慢商品优先评估适度折扣方案（需经人工审批）。")).toBeInTheDocument()
  expect(screen.getByText(/本分析仅基于本店只读数据库查询结果/)).toBeInTheDocument()

  const progressCard = screen.getByRole("region", { name: "只读查询进度" })
  expect(progressCard).toHaveTextContent("共 4 步")
  expect(progressCard).toHaveTextContent("库存周转与低库存预警")

  const factsAside = screen.getByRole("complementary", { name: "数据库事实" })
  expect(factsAside).toHaveTextContent("11/14–11/21（近 7 日）")
  expect(factsAside).toHaveTextContent("库存周转与低库存预警（18 ms） → 经营概览与销量排行（12 ms）")
})

it("aborts in-flight SSE stream when clicking stop generation", async () => {
  let capturedSignal: AbortSignal | undefined
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(session))
    .mockImplementationOnce((_url: string, init?: RequestInit) => {
      capturedSignal = init?.signal as AbortSignal | undefined
      const encoder = new TextEncoder()
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              "event: step\ndata: {\"step\":\"context\",\"title\":\"确认店铺和请求上下文\",\"status\":\"running\"}\n\n",
            ),
          )
        },
      })
      return Promise.resolve(
        new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
      )
    })

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/")
  render(<AppRouter />)

  await sendQuestion("帮我分析最近 30 天销量趋势")

  expect(await screen.findByText("流式回答中")).toBeInTheDocument()
  const stopBtn = await screen.findByRole("button", { name: "停止生成" })
  fireEvent.click(stopBtn)

  expect(await screen.findByText("已停止当前回答生成")).toBeInTheDocument()
  expect(capturedSignal?.aborted).toBe(true)
})

it("displays error alert and preserves question when SSE emits error event", async () => {
  const question = "SKU-001 最近 7 天销量如何"
  const frames = [
    "event: step\ndata: {\"step\":\"recognize\",\"title\":\"识别运营意图与约束\",\"status\":\"running\"}\n\n",
    "event: error\ndata: {\"code\":\"MODEL_UNAVAILABLE\",\"message\":\"模型服务暂时不可用，请稍后重试。\"}\n\n",
  ]
  openAgent(buildSseResponse(frames))
  await sendQuestion(question)

  expect(await screen.findByRole("alert")).toHaveTextContent("暂时无法完成查询")
  expect(screen.getByRole("textbox", { name: "输入查数问题" })).toHaveValue(question)
})
