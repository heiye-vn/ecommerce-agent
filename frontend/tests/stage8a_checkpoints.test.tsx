import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import AppRouter from "../src/router"

const session = {
  access_token: "stage8a-test-token",
  user: { id: 1, username: "ops.demo", name: "沙箱运营" },
  shops: [{ id: 19, organization_id: 1, name: "轻食旗舰店", timezone: "Asia/Shanghai", roles: ["operator"] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, "", "/")
})

it("restores approval_resumed message card and loads checkpoint trace drawer on demand", async () => {
  const sessionDetail = {
    id: 401,
    shop_id: 19,
    title: "给 SKU-001 创建 8 折促销",
    has_pending_plan: false,
    awaiting_follow_up: null,
    interrupted_workflows: 0,
    created_at: "2026-12-01T09:00:00+08:00",
    updated_at: "2026-12-01T09:05:00+08:00",
    messages: [
      {
        id: 11,
        role: "user",
        content: "确认刚才的方案",
        created_at: "2026-12-01T09:00:00+08:00",
        answer: null,
      },
      {
        id: 12,
        role: "assistant",
        content: "已提交人工审批，审批单号 APR-20261201-01，等待本店其他审批员处理。",
        created_at: "2026-12-01T09:00:02+08:00",
        answer: {
          kind: "promotion_submitted",
          message: "已提交人工审批，审批单号 APR-20261201-01，等待本店其他审批员处理。",
          session_id: 401,
          task_id: 91,
          tool_calls: 1,
          workflow_thread_id: "shop-19-session-401-approval-77",
          workflow_status: "interrupted",
          submission: {
            promotion_id: 501,
            promotion_no: "PRM-20261201-01",
            name: "轻食促销",
            version: 1,
            status: "pending_approval",
            approval_id: 77,
            approval_no: "APR-20261201-01",
            approval_status: "pending",
            sku_code: "SKU-001",
            original_price: "199.00",
            cost_price: "100.00",
            promotion_price: "159.20",
            below_cost: false,
            risk_warnings: [],
            starts_at: "2026-11-26T00:00:00+08:00",
            ends_at: "2026-11-29T00:00:00+08:00",
            timezone: "Asia/Shanghai",
            replayed: false,
          },
        },
      },
      {
        id: 13,
        role: "assistant",
        content: "促销活动审批已通过并自动恢复执行：APR-20261201-01（关联单据 PRM-20261201-01），审批人：李审批。\n审批意见：毛利合规，同意排期。",
        created_at: "2026-12-01T09:05:00+08:00",
        answer: {
          kind: "approval_resumed",
          message: "促销活动审批已通过并自动恢复执行：APR-20261201-01（关联单据 PRM-20261201-01），审批人：李审批。\n审批意见：毛利合规，同意排期。",
          session_id: 401,
          tool_calls: 0,
          workflow_thread_id: "shop-19-session-401-approval-77",
          workflow_status: "resumed_approved",
          approval_resolution: {
            approval_id: 77,
            approval_no: "APR-20261201-01",
            resource_type: "promotion",
            resource_no: "PRM-20261201-01",
            decision: "approved",
            approver_name: "李审批",
            decision_comment: "毛利合规，同意排期。",
            execution_status: "succeeded",
            execution_message: "已生成排期任务并完成生效预热。",
            job_no: "JOB-20261201-01",
            thread_id: "shop-19-session-401-approval-77",
            resumed_at: "2026-12-01T09:05:00+08:00",
          },
        },
      },
    ],
  }

  const checkpointsPayload = {
    session_id: 401,
    shop_id: 19,
    main_thread_id: "shop-19-session-401",
    main_history: [
      {
        checkpoint_id: "cp-main-2",
        parent_checkpoint_id: "cp-main-1",
        step: 1,
        source: "loop",
        next_nodes: [],
        writes_keys: ["confirm_active_plan"],
        interrupted: false,
        state_preview: { message: "确认刚才的方案", task_type: "promotion_submit", answer_kind: "promotion_submitted" },
        created_at: "2026-12-01T09:00:02+08:00",
      },
    ],
    approval_workflows: [
      {
        approval_id: 77,
        approval_no: "APR-20261201-01",
        resource_type: "promotion",
        thread_id: "shop-19-session-401-approval-77",
        status: "resumed_approved",
        interrupt_payload: { approval_no: "APR-20261201-01" },
        resume_payload: { decision: "approved", approver_name: "李审批" },
        resumed_message_id: 13,
        created_at: "2026-12-01T09:00:03+08:00",
        resumed_at: "2026-12-01T09:05:00+08:00",
        history: [
          {
            checkpoint_id: "cp-wf-2",
            parent_checkpoint_id: "cp-wf-1",
            step: 2,
            source: "loop",
            next_nodes: [],
            writes_keys: ["finalize_after_decision"],
            interrupted: false,
            state_preview: { decision: "approved" },
            created_at: "2026-12-01T09:05:00+08:00",
          },
          {
            checkpoint_id: "cp-wf-1",
            parent_checkpoint_id: "cp-wf-0",
            step: 1,
            source: "loop",
            next_nodes: ["await_human_approval"],
            writes_keys: ["prepare_interrupt"],
            interrupted: true,
            state_preview: { approval_no: "APR-20261201-01" },
            created_at: "2026-12-01T09:00:03+08:00",
          },
        ],
      },
    ],
  }

  const request = vi.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith("/api/auth/refresh")) return Promise.resolve(Response.json(session))
    if (url.includes("/agent/sessions/401/checkpoints")) return Promise.resolve(Response.json(checkpointsPayload))
    if (url.includes("/agent/sessions/401")) return Promise.resolve(Response.json(sessionDetail))
    return Promise.resolve(Response.json({ detail: "unexpected" }, { status: 404 }))
  })

  vi.stubGlobal("fetch", request)
  window.history.replaceState(null, "", "/?session=401")
  render(<AppRouter />)

  // 自动恢复并渲染独立追加的 approval_resumed 卡片
  expect(await screen.findByText("审批结果自动恢复卡片")).toBeInTheDocument()
  expect(screen.getAllByText("APR-20261201-01").length).toBeGreaterThanOrEqual(1)
  expect(screen.getByText("JOB-20261201-01")).toBeInTheDocument()
  expect(screen.getAllByText(/审批意见：毛利合规，同意排期/).length).toBeGreaterThanOrEqual(1)

  // 未点击执行轨迹前不预拉取 checkpoints
  expect(request.mock.calls.some(call => String(call[0]).includes("/checkpoints"))).toBe(false)

  // 点击顶部执行轨迹按钮按需拉取 checkpoints 并打开抽屉
  const traceBtn = screen.getAllByRole("button", { name: /执行轨迹/ })[0]
  fireEvent.click(traceBtn)

  expect(await screen.findByText("人机协同审批断点（interrupt）")).toBeInTheDocument()
  expect(await screen.findByText("主对话图状态快照（State History）")).toBeInTheDocument()
  expect(screen.getByText("shop-19-session-401")).toBeInTheDocument()
  expect(screen.getByText(/Step 1 · loop · 中断挂起/)).toBeInTheDocument()

  // 点击抽屉顶部刷新按钮触发第二次 checkpoints 拉取
  const refreshBtn = screen.getByRole("button", { name: "刷新执行轨迹" })
  fireEvent.click(refreshBtn)
  await waitFor(() => {
    const cpCalls = request.mock.calls.filter(call => String(call[0]).includes("/checkpoints"))
    expect(cpCalls).toHaveLength(2)
  })
})
