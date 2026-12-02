import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const session = {
  access_token: "stage8b-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

function buildSseResponse(finalAnswer: Record<string, unknown>) {
  const events = [
    `event: step\ndata: ${JSON.stringify({ step: "delegate", tool_name: "supervisor", title: "Supervisor 拆解并编排跨领域任务", detail: "委派 经营分析专家 → 售后风控专家 → 规则知识库专家", status: "done" })}\n\n`,
    `event: step\ndata: ${JSON.stringify({ step: "subgraph", tool_name: "analytics_subgraph", title: "委派经营分析子图（周转 / 热销 / 巡检）", status: "done" })}\n\n`,
    `event: delta\ndata: ${JSON.stringify({ text: "已完成跨领域协同只读分析。" })}\n\n`,
    `event: final\ndata: ${JSON.stringify(finalAnswer)}\n\n`,
  ].join("")
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(events))
        controller.close()
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  )
}

it("fills composite prompt example and renders Supervisor multi-agent card with sub-results", async () => {
  const supervisorAnswer = {
    kind: "analytics_report",
    message: "已完成跨领域协同只读分析。",
    session_id: 801,
    task_id: 199,
    tool_calls: 4,
    sales: null,
    analytics_report: {
      headline: "轻食旗舰店 跨领域协同分析（经营分析专家 + 售后风控专家 + 规则知识库专家）",
      facts: [
        "SKU-003 近 7 天周转率偏低。",
        "异常订单 ORD-20261114-01 可退余额 ¥68.00。",
      ],
      suggestions: [
        "可优先对滞销商品做阶梯折扣促销，并结合售后规则复核异常订单。",
      ],
      methodology: "LangGraph Supervisor 调度多专职只读子图联合查询。",
      data_window: "2026-11-14 ~ 2026-11-21",
      orchestration_mode: "supervisor",
      delegated_agents: ["经营分析专家", "售后风控专家", "规则知识库专家"],
      tools_used: ["get_inventory_turnover", "query_order", "search_knowledge"],
      tool_traces: [
        { tool_name: "get_inventory_turnover", label: "库存周转与低库存预警", summary: "6 个 SKU", duration_ms: 12, status: "succeeded" },
        { tool_name: "query_order", label: "订单售后只读诊断", summary: "命中 1 笔订单", duration_ms: 9, status: "succeeded" },
        { tool_name: "search_knowledge", label: "规则知识库混合检索", summary: "命中 1 条条款", duration_ms: 15, status: "succeeded" },
      ],
      action_hints: [],
      isolation_notice: "本跨领域分析由 LangGraph Supervisor 协调专职子图只读生成。",
    },
    order_result: {
      mode: "exception_list",
      items: [
        {
          order_id: 12,
          order_no: "ORD-20261114-01",
          status: "paid",
          fulfillment_status: "delayed",
          exception_type: "delivery_delay",
          exception_note: "物流揽收超时 48 小时",
          paid_amount: "68.00",
          refunded_amount: "0.00",
          refundable_amount: "68.00",
          can_refund: true,
          refund_block_reason: null,
          sku_codes: ["SKU-002"],
        },
      ],
    },
    knowledge: {
      citations: [
        {
          document_id: 3,
          doc_no: "SOP-AFTERSALES-01",
          title: "售后退款与异常处理规范",
          document_version: 2,
          chunk_id: 18,
          chunk_index: 1,
          section_title: "§2.1 物流延迟退款规则",
          page_label: "第 2 页",
          visibility_scope: "org_all",
          visibility_label: "全组织",
          excerpt: "配送延迟超 48 小时且客户发起赔付/退款申请，可核实后申请退款审批。",
          rerank_score: 0.95,
          vector_rank: 1,
          lexical_rank: 1,
        },
      ],
      vector_candidates: 2,
      lexical_candidates: 2,
      vector_degraded: false,
      rerank_degraded: false,
      isolation_notice: "仅解释规则。",
    },
  }

  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(session))
    .mockResolvedValueOnce(buildSseResponse(supervisorAnswer))

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/")
  render(<AppRouter />)

  const exampleBtn = await screen.findByRole("button", {
    name: /多 Agent 复合分析（周转 \+ 异常订单 \+ 规则）/,
  })
  fireEvent.click(exampleBtn)

  const input = screen.getByLabelText("输入查数问题") as HTMLInputElement
  expect(input.value).toContain("库存周转慢")
  expect(input.value).toContain("异常订单")
  expect(input.value).toContain("售后规则")

  const sendBtn = screen.getByRole("button", { name: "发送" })
  fireEvent.click(sendBtn)

  expect(await screen.findByText("Supervisor 多 Agent 协作")).toBeInTheDocument()
  expect(screen.getByText("经营分析专家")).toBeInTheDocument()
  expect(screen.getByText("售后风控专家")).toBeInTheDocument()
  expect(screen.getByText("规则知识库专家")).toBeInTheDocument()
  expect(screen.getByText("关联异常订单诊断（1 笔）")).toBeInTheDocument()
  expect(screen.getByText("ORD-20261114-01")).toBeInTheDocument()
  expect(screen.getByText("命中规则引用（1 条）")).toBeInTheDocument()
  expect(screen.getByText("《售后退款与异常处理规范》")).toBeInTheDocument()
  expect(screen.getByText("协同编排")).toBeInTheDocument()
})
