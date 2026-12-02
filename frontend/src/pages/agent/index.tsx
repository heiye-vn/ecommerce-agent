import {
  ArrowUpOutlined,
  BranchesOutlined,
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  HistoryOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons"
import { useQueryClient } from "@tanstack/react-query"
import { Alert, App as AntApp, Button, Drawer, Empty, Input, Spin } from "antd"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { Link, useSearchParams } from "react-router-dom"

import { ApiError, streamShopAgentQuery, type AgentStreamStep } from "../../api/client"
import {
  cancelPriceChangeRequest,
  cancelPromotionRequest,
  cancelRefundRequest,
  deleteAgentSessionRequest,
  fetchAgentSessionCheckpoints,
  fetchAgentSessionDetail,
  fetchAgentSessions,
  renameAgentSessionRequest,
  submitPriceChangeRequest,
  submitPromotionRequest,
  submitRefundRequest,
  type AgentSessionCheckpointsResponse,
  type AgentSessionSummary,
  type ApprovalResolutionSummary,
  type ConversationMemorySummary,
  type KnowledgeCitationItem,
  type PriceChangeSubmitResponse,
  type PromotionSubmitResponse,
  type RefundSubmitResponse,
  type ResearchActionHint,
} from "../../api/queries"
import type { ShopAccess, ShopReadProps } from "../../auth"
import RichMessage from "../../components/RichMessage"
import styles from "./index.module.css"

type Sales = {
  sku_code: string
  units_sold: number
  paid_orders: number
  start_date: string
  end_date: string
  timezone: string
}

type Promotion = {
  sku_code: string
  original_price: string
  cost_price?: string | null
  promotion_price: string
  below_cost?: boolean
  risk_warnings?: string[]
  discount: string
  duration_days: number
  available_qty: number | null
  minimum_qty: number
  starts_at: string | null
  ends_at: string | null
  timezone?: string
  conflict_check: "clear" | "conflict" | "unavailable"
  conflicting_promotions?: string[]
  plan_key?: string | null
}

type OrderDiagnosticItem = {
  order_id: number
  order_no: string
  status: string
  fulfillment_status: string
  exception_type: string | null
  exception_note: string | null
  paid_amount: string
  refunded_amount: string
  refundable_amount: string
  can_refund: boolean
  refund_block_reason: string | null
  sku_codes: string[]
}

type OrderQueryResult = {
  mode: "detail" | "exception_list"
  items: OrderDiagnosticItem[]
}

type RefundPreview = {
  order_id: number
  order_no: string
  order_status: string
  paid_amount: string
  refunded_amount: string
  in_flight_amount: string
  refundable_amount: string
  proposed_amount: string
  reason: string
  projected_order_status: string
  eligible: boolean
  block_reason: string | null
  plan_key: string | null
}

type PriceChangePreview = {
  sku_id: number
  sku_code: string
  product_name: string
  sku_status: string
  current_price: string
  cost_price: string
  proposed_price: string
  change_amount: string
  change_pct: string
  reason: string
  last_old_price?: string | null
  last_new_price?: string | null
  last_changed_at?: string | null
  eligible: boolean
  block_reason: string | null
  plan_key: string | null
}

type KnowledgeQaResult = {
  citations: KnowledgeCitationItem[]
  vector_candidates: number
  lexical_candidates: number
  vector_degraded: boolean
  rerank_degraded: boolean
  embedding_model?: string | null
  rerank_model?: string | null
  isolation_notice: string
}

type ResearchToolTraceItem = {
  tool_name: string
  label: string
  summary: string
  duration_ms: number
  status: "succeeded" | "failed"
}

type AnalyticsResearchReport = {
  headline: string
  facts: string[]
  suggestions: string[]
  methodology: string
  data_window?: string | null
  orchestration_mode?: "single" | "supervisor"
  delegated_agents?: string[]
  tools_used: string[]
  tool_traces: ResearchToolTraceItem[]
  action_hints?: ResearchActionHint[]
  isolation_notice: string
}

type Answer = {
  kind:
    | "sales"
    | "analytics_report"
    | "clarify"
    | "unsupported"
    | "not_found"
    | "promotion_clarify"
    | "promotion_preview"
    | "promotion_blocked"
    | "promotion_submitted"
    | "price_change_clarify"
    | "price_change_preview"
    | "price_change_blocked"
    | "price_change_submitted"
    | "order_info"
    | "refund_clarify"
    | "refund_preview"
    | "refund_blocked"
    | "refund_submitted"
    | "knowledge_qa"
    | "approval_resumed"
  message: string
  session_id?: number | null
  task_id?: number | null
  tool_calls: number
  sales: Sales | null
  analytics_report?: AnalyticsResearchReport | null
  promotion?: Promotion | null
  submission?: PromotionSubmitResponse | null
  price_change?: PriceChangePreview | null
  price_change_submission?: PriceChangeSubmitResponse | null
  order_result?: OrderQueryResult | null
  refund?: RefundPreview | null
  refund_submission?: RefundSubmitResponse | null
  knowledge?: KnowledgeQaResult | null
  approval_resolution?: ApprovalResolutionSummary | null
  workflow_thread_id?: string | null
  workflow_status?: "interrupted" | "resumed_approved" | "resumed_rejected" | "cancelled" | null
  memory_summary?: ConversationMemorySummary | null
}

type Failure = { kind: "expired" | "denied" | "unavailable"; message?: string }
type Turn = { question?: string; answer: Answer | null }
const example = "查一下 SKU-001 最近 7 天销量"
const researchExample = "帮我盘一下库存周转慢的商品，顺便看看这周哪些 SKU 卖得最好"
const healthExample = "帮我检查当前店铺商品资料异常，顺便出一版补货建议"
const supervisorExample = "帮我盘一下库存周转慢的商品，同时看看有哪些异常订单并结合售后规则说明退款条件"
const promotionExample = "帮我看看 SKU-001 最近 7 天销量，如果库存充足，就创建一个 8 折、持续 3 天的促销。"
const priceChangeExample = "把 SKU-001 常规售价调到 189 元，原因调整冬季常规售价"
const orderDiagExample = "帮我看下有哪些异常订单需要处理"
const refundExample = "给订单 ORD-20261111-01 退 89 元，原因部分商品售后"
const knowledgeExample = "审批通过之后，如果 SKU 的售价变了，系统还能按原方案排期吗？"
const basis = "近 7 个完整自然日；按已支付订单明细数量汇总，不扣除后续退款。"

function period(sales: Sales) {
  return `${sales.start_date} 00:00（含）至 ${sales.end_date} 00:00（不含）`
}

function localTime(value: string) {
  return value.slice(0, 16).replace("T", " ")
}

const sessionDateTimeFormatter = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
})

function formatSessionTime(value: string) {
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return localTime(value)
  return sessionDateTimeFormatter.format(parsed)
}

function sessionStatusLabel(item: AgentSessionSummary) {
  if (item.interrupted_workflows && item.interrupted_workflows > 0) return "待审批恢复"
  if (item.has_pending_plan) return "待确认方案"
  if (item.awaiting_follow_up === "promotion") return "待补全促销日期"
  if (item.awaiting_follow_up === "refund") return "待补全退款参数"
  if (item.awaiting_follow_up === "price_change") return "待补全调价参数"
  return null
}

function workflowStatusLabel(status: "interrupted" | "resumed_approved" | "resumed_rejected" | "cancelled") {
  if (status === "interrupted") return "断点挂起待审批"
  if (status === "resumed_approved") return "审批通过已恢复"
  if (status === "resumed_rejected") return "审批驳回已恢复"
  return "已撤回取消"
}

function resourceTypeLabel(resourceType: string) {
  if (resourceType === "promotion") return "促销活动"
  if (resourceType === "refund") return "订单退款"
  if (resourceType === "price_change") return "商品调价"
  return resourceType
}

function parseUrlSessionId(raw: string | null): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null
  const num = Number(raw)
  return Number.isSafeInteger(num) && num > 0 ? num : null
}

export default function AgentPage({
  shopName,
  shops,
  onSelectShop,
  ...props
}: ShopReadProps & {
  shopName: string
  shops?: ShopAccess[]
  onSelectShop?: (shopId: number) => void
}) {
  const { message: toast } = AntApp.useApp()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [message, setMessage] = useState(() => searchParams.get("q") ?? "")
  const [turns, setTurns] = useState<Turn[]>([])
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [sessionShopId, setSessionShopId] = useState<number | null>(null)
  const [awaitingFollowUp, setAwaitingFollowUp] = useState<"promotion" | "refund" | "price_change" | null>(null)
  const [submission, setSubmission] = useState<PromotionSubmitResponse | null>(null)
  const [refundSubmission, setRefundSubmission] = useState<RefundSubmitResponse | null>(null)
  const [priceSubmission, setPriceSubmission] = useState<PriceChangeSubmitResponse | null>(null)
  const [selectedCitationIdx, setSelectedCitationIdx] = useState(0)
  const [submittingPlan, setSubmittingPlan] = useState(false)
  const [cancellingPlan, setCancellingPlan] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [pending, setPending] = useState(false)
  const [streamSteps, setStreamSteps] = useState<AgentStreamStep[]>([])
  const [streamText, setStreamText] = useState("")
  const [stoppedByUser, setStoppedByUser] = useState(false)

  const [historyOpen, setHistoryOpen] = useState(false)
  const [sessionsLoading, setSessionsLoading] = useState(false)
  const [sessionsError, setSessionsError] = useState<string | null>(null)
  const [sessionList, setSessionList] = useState<AgentSessionSummary[]>([])
  const [loadingSessionDetail, setLoadingSessionDetail] = useState(false)
  const [editingSessionId, setEditingSessionId] = useState<number | null>(null)
  const [editingTitle, setEditingTitle] = useState("")
  const [mutatingSessionId, setMutatingSessionId] = useState<number | null>(null)

  const [traceOpen, setTraceOpen] = useState(false)
  const [traceLoading, setTraceLoading] = useState(false)
  const [traceError, setTraceError] = useState<string | null>(null)
  const [checkpointData, setCheckpointData] = useState<AgentSessionCheckpointsResponse | null>(null)
  const [memorySummary, setMemorySummary] = useState<ConversationMemorySummary | null>(null)
  const [memoryExpanded, setMemoryExpanded] = useState(false)

  const active = useRef<AbortController | null>(null)
  const threadRef = useRef<HTMLDivElement | null>(null)
  const handledUrlSessionRef = useRef<number | null>(null)

  useEffect(() => () => active.current?.abort(), [])

  // 切换店铺时收起历史抽屉与执行轨迹抽屉，避免残留跨店状态
  useEffect(() => {
    setHistoryOpen(false)
    setSessionList([])
    setSessionsError(null)
    setEditingSessionId(null)
    setTraceOpen(false)
    setCheckpointData(null)
    setTraceError(null)
    setMemorySummary(null)
    setMemoryExpanded(false)
  }, [props.shopId])

  useEffect(() => {
    const el = threadRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [turns.length, streamText, pending])

  function applyAnswerSideEffects(answer: Answer) {
    setSelectedCitationIdx(0)
    if (answer.submission) {
      setSubmission(answer.submission)
      setRefundSubmission(null)
      setPriceSubmission(null)
    } else if (answer.refund_submission) {
      setRefundSubmission(answer.refund_submission)
      setSubmission(null)
      setPriceSubmission(null)
    } else if (answer.price_change_submission) {
      setPriceSubmission(answer.price_change_submission)
      setSubmission(null)
      setRefundSubmission(null)
    } else if (answer.kind !== "unsupported") {
      setSubmission(null)
      setRefundSubmission(null)
      setPriceSubmission(null)
    }
    if (answer.kind === "promotion_clarify") {
      setAwaitingFollowUp("promotion")
    } else if (answer.kind === "refund_clarify") {
      setAwaitingFollowUp("refund")
    } else if (answer.kind === "price_change_clarify") {
      setAwaitingFollowUp("price_change")
    } else {
      setAwaitingFollowUp(null)
    }
  }

  async function restoreSession(targetSessionId: number, syncUrl: boolean) {
    setLoadingSessionDetail(true)
    setFailure(null)
    setActionError(null)
    setStoppedByUser(false)
    setStreamSteps([])
    setStreamText("")
    handledUrlSessionRef.current = targetSessionId
    try {
      const detail = await fetchAgentSessionDetail(props, targetSessionId)
      const restoredTurns: Turn[] = []
      for (let i = 0; i < detail.messages.length; i += 1) {
        const msg = detail.messages[i]
        if (msg.role === "user") {
          const next = detail.messages[i + 1]
          if (next && next.role === "assistant") {
            const ans = (next.answer as Answer | null) ?? {
              kind: "clarify",
              message: next.content,
              session_id: detail.id,
              tool_calls: 0,
              sales: null,
            }
            restoredTurns.push({ question: msg.content, answer: ans })
            i += 1
          } else {
            restoredTurns.push({ question: msg.content, answer: null })
          }
        } else {
          const ans = (msg.answer as Answer | null) ?? {
            kind: "clarify",
            message: msg.content,
            session_id: detail.id,
            tool_calls: 0,
            sales: null,
          }
          restoredTurns.push({ answer: ans })
        }
      }
      setTurns(restoredTurns)
      setSessionId(detail.id)
      setSessionShopId(detail.shop_id)
      setMemorySummary(detail.memory_summary ?? null)
      setMemoryExpanded(false)
      const lastAnswer = restoredTurns[restoredTurns.length - 1]?.answer
      if (lastAnswer) {
        applyAnswerSideEffects(lastAnswer)
      } else {
        setSubmission(null)
        setRefundSubmission(null)
        setPriceSubmission(null)
        setAwaitingFollowUp(detail.awaiting_follow_up)
      }
      if (syncUrl && searchParams.get("session") !== String(detail.id)) {
        setSearchParams({ session: String(detail.id) }, { replace: true })
      }
      setHistoryOpen(false)
    } catch (error) {
      if (error instanceof ApiError) {
        setFailure(
          error.status === 401
            ? { kind: "expired" }
            : error.status === 403
              ? { kind: "denied", message: error.message }
              : { kind: "unavailable", message: error.message },
        )
      } else {
        setFailure({ kind: "unavailable", message: "加载历史会话失败，请重试。" })
      }
    } finally {
      setLoadingSessionDetail(false)
    }
  }

  // 仅在 URL 明确携带 ?session=<id> 且当前尚未处于该会话上下文时自动恢复；普通打开 / 不发多余请求
  const urlSessionParam = searchParams.get("session")
  useEffect(() => {
    const parsed = parseUrlSessionId(urlSessionParam)
    if (parsed === null) {
      handledUrlSessionRef.current = null
      return
    }
    if (parsed === sessionId || parsed === handledUrlSessionRef.current) return
    void restoreSession(parsed, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlSessionParam, props.shopId])

  async function loadSessionList() {
    setSessionsLoading(true)
    setSessionsError(null)
    try {
      const items = await fetchAgentSessions(props, 30)
      setSessionList(items)
    } catch (error) {
      setSessionsError(error instanceof ApiError ? error.message : "加载历史会话列表失败。")
    } finally {
      setSessionsLoading(false)
    }
  }

  function openHistoryDrawer() {
    setHistoryOpen(true)
    void loadSessionList()
  }

  async function loadSessionCheckpoints(targetSessionId: number) {
    setTraceLoading(true)
    setTraceError(null)
    try {
      const data = await fetchAgentSessionCheckpoints(props, targetSessionId, 30)
      setCheckpointData(data)
    } catch (error) {
      setTraceError(error instanceof ApiError ? error.message : "加载 LangGraph 执行轨迹失败。")
    } finally {
      setTraceLoading(false)
    }
  }

  function openCheckpointDrawer(targetSessionId?: number) {
    const idToLoad = targetSessionId ?? sessionId
    if (idToLoad === null) return
    setTraceOpen(true)
    void loadSessionCheckpoints(idToLoad)
  }

  async function handleSaveRename(targetId: number) {
    const trimmed = editingTitle.trim()
    if (!trimmed) {
      toast?.warning?.("会话标题不能为空")
      return
    }
    setMutatingSessionId(targetId)
    try {
      const updated = await renameAgentSessionRequest(props, targetId, trimmed)
      setSessionList(prev => prev.map(item => (item.id === targetId ? updated : item)))
      setEditingSessionId(null)
      toast?.success?.("会话标题已更新")
    } catch (error) {
      toast?.error?.(error instanceof ApiError ? error.message : "重命名失败")
    } finally {
      setMutatingSessionId(null)
    }
  }

  async function handleDeleteSession(targetId: number) {
    setMutatingSessionId(targetId)
    try {
      await deleteAgentSessionRequest(props, targetId)
      setSessionList(prev => prev.filter(item => item.id !== targetId))
      if (sessionId === targetId) {
        reset()
      }
      toast?.success?.("已删除会话")
    } catch (error) {
      toast?.error?.(error instanceof ApiError ? error.message : "删除失败")
    } finally {
      setMutatingSessionId(null)
    }
  }

  function upsertStreamStep(nextStep: AgentStreamStep) {
    setStreamSteps(prev => {
      const keyOf = (s: AgentStreamStep) => `${s.step}:${s.tool_name ?? ""}`
      const targetKey = keyOf(nextStep)
      const idx = prev.findIndex(item => keyOf(item) === targetKey)
      if (idx === -1) return [...prev, nextStep]
      const updated = [...prev]
      updated[idx] = nextStep
      return updated
    })
  }

  function handleStopGeneration() {
    if (!active.current) return
    active.current.abort()
    active.current = null
    setPending(false)
    setStoppedByUser(true)
  }

  async function submitQuestion(rawQuestion: string) {
    const question = rawQuestion.trim()
    if (!question || active.current) return
    const controller = new AbortController()
    active.current = controller
    setPending(true)
    setFailure(null)
    setActionError(null)
    setStoppedByUser(false)
    setStreamText("")
    setStreamSteps([])
    const baseTurns = turns.filter(item => item.answer !== null)
    setTurns([...baseTurns, { question, answer: null }])
    try {
      const answer = await streamShopAgentQuery<Answer>(props, {
        signal: controller.signal,
        payload: {
          message: question,
          ...(sessionId !== null && { session_id: sessionId }),
        },
        onStep: upsertStreamStep,
        onDelta: chunk => setStreamText(prev => prev + chunk),
      })
      if (controller.signal.aborted) return
      const completed = { question, answer }
      setTurns([...baseTurns, completed])
      applyAnswerSideEffects(answer)
      if (answer.memory_summary) {
        setMemorySummary(answer.memory_summary)
      }
      if (answer.session_id) {
        handledUrlSessionRef.current = answer.session_id
        setSessionId(answer.session_id)
        if (sessionShopId === null) setSessionShopId(props.shopId)
        if (searchParams.get("session") !== String(answer.session_id)) {
          setSearchParams({ session: String(answer.session_id) }, { replace: true })
        }
      }
      if (answer.submission) {
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "promotions"] })
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      } else if (answer.refund_submission) {
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "refunds"] })
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "orders"] })
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      } else if (answer.price_change_submission) {
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "price-changes"] })
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "catalog"] })
        await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      }
      setMessage("")
    } catch (error) {
      if (controller.signal.aborted) return
      if (error instanceof ApiError) {
        setFailure(
          error.status === 401
            ? { kind: "expired" }
            : error.status === 403
              ? { kind: "denied", message: error.message }
              : { kind: "unavailable", message: error.message },
        )
      } else {
        setFailure({ kind: "unavailable" })
      }
    } finally {
      active.current = null
      if (!controller.signal.aborted) setPending(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void submitQuestion(message)
  }

  async function handleConfirmSubmit() {
    if (!promotion || !promotion.starts_at) return
    setActionError(null)
    setSubmittingPlan(true)
    try {
      const prefix = sessionId !== null ? `agent-session-${sessionId}` : "agent-plan"
      const key = promotion.plan_key ? `${prefix}-plan-${promotion.plan_key}` : undefined
      const created = await submitPromotionRequest(
        props,
        {
          sku_code: promotion.sku_code,
          discount: promotion.discount,
          start_date: promotion.starts_at.slice(0, 10),
          duration_days: promotion.duration_days,
        },
        key,
      )
      setSubmission(created)
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "promotions"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.(
        created.replayed
          ? `已命中幂等保护，返回原审批单 ${created.approval_no}`
          : `已提交人工审批（审批单 ${created.approval_no}）`,
      )
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "提交审批失败，请稍后重试。")
    } finally {
      setSubmittingPlan(false)
    }
  }

  async function handleConfirmRefundSubmit() {
    if (!refundPreview || !refundPreview.eligible) return
    setActionError(null)
    setSubmittingPlan(true)
    try {
      const prefix = sessionId !== null ? `agent-session-${sessionId}` : "agent-refund"
      const key = refundPreview.plan_key ? `${prefix}-refund-${refundPreview.plan_key}` : undefined
      const created = await submitRefundRequest(
        props,
        {
          order_id: refundPreview.order_id,
          amount: refundPreview.proposed_amount,
          reason: refundPreview.reason,
        },
        key,
      )
      setRefundSubmission(created)
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "refunds"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "orders"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.(
        created.replayed
          ? `已命中幂等保护，返回原退款审批单 ${created.approval_no}`
          : `已提交退款审批（审批单 ${created.approval_no}）`,
      )
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "提交退款审批失败，请稍后重试。")
    } finally {
      setSubmittingPlan(false)
    }
  }

  async function handleWithdrawSubmission() {
    if (!submission) return
    setActionError(null)
    setCancellingPlan(true)
    try {
      const updated = await cancelPromotionRequest(props, submission.promotion_id)
      setSubmission({ ...submission, status: updated.status, approval_status: "cancelled" })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "promotions"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.("已撤回该待审批申请")
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "撤回失败，请重试。")
    } finally {
      setCancellingPlan(false)
    }
  }

  async function handleWithdrawRefundSubmission() {
    if (!refundSubmission) return
    setActionError(null)
    setCancellingPlan(true)
    try {
      const updated = await cancelRefundRequest(props, refundSubmission.refund_id)
      setRefundSubmission({ ...refundSubmission, status: updated.status, approval_status: "cancelled" })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "refunds"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "orders"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.("已撤回该退款审批申请")
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "撤回失败，请重试。")
    } finally {
      setCancellingPlan(false)
    }
  }

  async function handleConfirmPriceChangeSubmit() {
    if (!pricePreview || !pricePreview.eligible) return
    setActionError(null)
    setSubmittingPlan(true)
    try {
      const prefix = sessionId !== null ? `agent-session-${sessionId}` : "agent-price"
      const key = pricePreview.plan_key ? `${prefix}-price-${pricePreview.plan_key}` : undefined
      const created = await submitPriceChangeRequest(
        props,
        {
          sku_code: pricePreview.sku_code,
          new_price: pricePreview.proposed_price,
          reason: pricePreview.reason,
        },
        key,
      )
      setPriceSubmission(created)
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "price-changes"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "catalog"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.(
        created.replayed
          ? `已命中幂等保护，返回原调价审批单 ${created.approval_no}`
          : `已提交调价审批（审批单 ${created.approval_no}）`,
      )
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "提交调价审批失败，请稍后重试。")
    } finally {
      setSubmittingPlan(false)
    }
  }

  async function handleWithdrawPriceChangeSubmission() {
    if (!priceSubmission) return
    setActionError(null)
    setCancellingPlan(true)
    try {
      const updated = await cancelPriceChangeRequest(props, priceSubmission.request_id)
      setPriceSubmission({ ...priceSubmission, status: updated.status, approval_status: "cancelled" })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "price-changes"] })
      await queryClient.invalidateQueries({ queryKey: ["shop", props.shopId, "approvals"] })
      toast?.success?.("已撤回该调价审批申请")
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "撤回失败，请重试。")
    } finally {
      setCancellingPlan(false)
    }
  }

  function reset() {
    active.current?.abort()
    active.current = null
    handledUrlSessionRef.current = null
    setPending(false)
    setTurns([])
    setSessionId(null)
    setSessionShopId(null)
    setAwaitingFollowUp(null)
    setSubmission(null)
    setRefundSubmission(null)
    setPriceSubmission(null)
    setSelectedCitationIdx(0)
    setStreamSteps([])
    setStreamText("")
    setStoppedByUser(false)
    setActionError(null)
    setMessage("")
    setFailure(null)
    setTraceOpen(false)
    setCheckpointData(null)
    setTraceError(null)
    setMemorySummary(null)
    setMemoryExpanded(false)
    if (searchParams.has("session")) {
      const nextParams = new URLSearchParams(searchParams)
      nextParams.delete("session")
      setSearchParams(nextParams, { replace: true })
    }
  }

  const turn = turns[turns.length - 1] ?? null
  const earlierTurns = turns.slice(0, -1)
  const previousTurn = earlierTurns[earlierTurns.length - 1] ?? null
  const answer = turn?.answer ?? null
  const sales = answer ? answer.sales : awaitingFollowUp === "promotion" ? previousTurn?.answer?.sales ?? null : null
  const promotion = answer ? answer.promotion : awaitingFollowUp === "promotion" ? previousTurn?.answer?.promotion ?? null : null
  const refundPreview = answer?.refund ?? null
  const pricePreview = answer?.price_change ?? null
  const orderResult = answer?.order_result ?? null
  const knowledgeResult = answer?.knowledge ?? null
  const researchReport = answer?.analytics_report ?? null
  const approvalResolution = answer?.approval_resolution ?? null
  const citations = knowledgeResult?.citations ?? []
  const selectedCitation = citations[selectedCitationIdx] ?? citations[0] ?? null
  const awaitingDate = answer?.kind === "promotion_clarify"
  const awaitingRefundDetails = answer?.kind === "refund_clarify"
  const awaitingPriceDetails = answer?.kind === "price_change_clarify"
  const crossShopActive = sessionId !== null && sessionShopId !== null && sessionShopId !== props.shopId
  const riskWarnings = promotion?.risk_warnings ?? []
  const canConfirmPreview = Boolean(
    answer?.kind === "promotion_preview"
    && promotion?.starts_at
    && promotion.ends_at
    && promotion.conflict_check === "clear"
    && !submission
    && !crossShopActive,
  )
  const canConfirmRefund = Boolean(
    answer?.kind === "refund_preview"
    && refundPreview?.eligible
    && !refundSubmission
    && !crossShopActive,
  )
  const canConfirmPrice = Boolean(
    answer?.kind === "price_change_preview"
    && pricePreview?.eligible
    && !priceSubmission
    && !crossShopActive,
  )

  const progressStage = approvalResolution
    ? 5
    : submission || refundSubmission || priceSubmission
      ? (submission?.status === "cancelled" || refundSubmission?.status === "cancelled" || priceSubmission?.status === "cancelled") ? 2 : 3
      : answer?.kind === "promotion_preview" || answer?.kind === "refund_preview" || answer?.kind === "price_change_preview"
        ? 2
        : sales || promotion || refundPreview || pricePreview
          ? 1
          : 0

  const headerTitle = approvalResolution
    ? `${approvalResolution.approval_no} 审批恢复汇报`
    : submission
      ? `${submission.sku_code} 促销审批`
      : refundSubmission
        ? `${refundSubmission.order_no} 退款审批`
        : priceSubmission
          ? `${priceSubmission.sku_code} 调价审批`
          : pricePreview
            ? `${pricePreview.sku_code} 调价方案`
            : refundPreview
              ? `${refundPreview.order_no} 退款方案`
              : researchReport
                ? researchReport.headline
                : orderResult
                  ? "订单售后与异常排查"
                  : knowledgeResult && turn
                    ? (turn.question && turn.question.length > 22
                      ? `${turn.question.slice(0, 22)}…`
                      : (turn.question ?? "知识库规则问答"))
                    : promotion
                      ? `${promotion.sku_code} 促销方案`
                      : sales
                        ? `查询 ${sales.sku_code} 近 7 天销量`
                        : "查数、促销、调价、售后与规则问答"

  const headerBadge = pending
    ? "流式回答中"
    : approvalResolution
      ? (approvalResolution.decision === "approved" ? "审批通过已恢复" : "审批已驳回")
      : submission || refundSubmission || priceSubmission
        ? "待人工审批"
        : promotion || refundPreview || pricePreview
          ? "方案生成"
          : researchReport
            ? (researchReport.orchestration_mode === "supervisor" ? "Supervisor 协同" : "多步只读分析")
            : knowledgeResult
              ? "知识库只读问答"
              : "只读查询"

  const originShopName = shops?.find(s => s.id === sessionShopId)?.name ?? "原店铺"

  function prefillDraftEdit(template: string) {
    setMessage(template)
    toast?.info?.("已将当前方案参数填入输入框，请按需调整后发送。")
  }

  return <main className={styles.page}>
    <nav className={styles.breadcrumb} aria-label="面包屑"><span>运营工作台</span><span aria-hidden="true">/</span><strong aria-current="page">Agent 对话</strong></nav>
    <h1>Agent 对话</h1>
    <div className={styles.pageActions}>
      <p className={styles.summary}>用自然语言查询业务数据、检索运营规则，或生成促销、调价与退款方案提交人工审批。</p>
      <div className={styles.actionGroup}>
        {sessionId !== null && !crossShopActive && (
          <Button icon={<BranchesOutlined />} onClick={() => openCheckpointDrawer()} disabled={pending}>
            执行轨迹
          </Button>
        )}
        <Button icon={<HistoryOutlined />} onClick={openHistoryDrawer} disabled={pending}>历史会话</Button>
        {turns.length > 0 && <Button icon={<PlusOutlined />} onClick={reset} disabled={pending}>新建会话</Button>}
      </div>
    </div>

    <div className={styles.grid}>
      <section className={styles.conversation} aria-labelledby="conversation-heading">
        <header className={styles.panelHeader}>
          <div><h2 id="conversation-heading">{headerTitle}</h2>
            <p>当前店铺 · {shopName}</p></div>
          <span className={styles.pill}>{headerBadge}</span>
        </header>
        <div ref={threadRef} className={styles.thread}>
          {loadingSessionDetail && (
            <div className={styles.streamBanner} role="status">
              <Spin size="small" />
              <div>
                <strong>正在恢复历史会话</strong>
                <span>同步多轮对话记录与方案快照…</span>
              </div>
            </div>
          )}
          {crossShopActive && (
            <Alert
              type="warning"
              showIcon
              message="当前已切换至其他店铺"
              description={`不能在当前店铺确认「${originShopName}」的会话方案，继续发送或确认将被跨店拦截；您可以切回原店铺继续操作，或新建当前店铺会话。`}
              action={
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {onSelectShop && sessionShopId !== null && (
                    <Button size="small" type="primary" onClick={() => onSelectShop(sessionShopId)}>
                      切回{originShopName}
                    </Button>
                  )}
                  <Button size="small" onClick={reset}>新建当前店铺会话</Button>
                </div>
              }
            />
          )}
          {memorySummary && (
            <section className={styles.memoryBanner} aria-label="长对话记忆压缩">
              <div className={styles.memoryHeader}>
                <div className={styles.memoryTitleRow}>
                  <span className={styles.pillApproved}>长对话记忆压缩</span>
                  <span className={styles.memoryStats}>
                    已压缩 {memorySummary.summarized_message_count} 条早期消息 · 保留最近 {memorySummary.window_size} 条原文
                    {memorySummary.estimated_tokens_saved > 0 && ` · 省约 ${memorySummary.estimated_tokens_saved} tokens`}
                  </span>
                </div>
                <Button
                  size="small"
                  aria-expanded={memoryExpanded}
                  aria-label={memoryExpanded ? "收起记忆摘要" : "展开记忆摘要"}
                  onClick={() => setMemoryExpanded(prev => !prev)}
                >
                  {memoryExpanded ? "收起摘要" : "展开摘要"}
                </Button>
              </div>
              {memorySummary.key_entities.length > 0 && (
                <div className={styles.tracePills}>
                  {memorySummary.key_entities.map(ent => (
                    <span key={ent} className={styles.traceTag}>{ent}</span>
                  ))}
                </div>
              )}
              {memoryExpanded && (
                <pre className={styles.memoryText}>{memorySummary.summary_text}</pre>
              )}
            </section>
          )}
          {!turn && !loadingSessionDetail && <div className={styles.welcome}>
            <p>输入商品 SKU、订单号、运营规则问题或售后需求，或从下面的示例开始。</p>
            <div className={styles.examples}>
              <Button onClick={() => setMessage(example)}>{example}</Button>
              <Button onClick={() => setMessage(researchExample)}>试用周转与热销分析</Button>
              <Button onClick={() => setMessage(healthExample)}>商品资料巡检与补货建议</Button>
              <Button onClick={() => setMessage(supervisorExample)}>多 Agent 复合分析（周转 + 异常订单 + 规则）</Button>
              <Button onClick={() => setMessage(promotionExample)}>试用促销方案预览</Button>
              <Button onClick={() => setMessage(priceChangeExample)}>试用商品调价方案</Button>
              <Button onClick={() => setMessage(orderDiagExample)}>查询异常订单</Button>
              <Button onClick={() => setMessage(refundExample)}>试用订单退款方案</Button>
              <Button onClick={() => setMessage(knowledgeExample)}>试用规则问答（售价变更复核）</Button>
            </div>
          </div>}
          {earlierTurns.map((item, idx) => (
            <div key={`earlier-${idx}`} className={styles.earlierTurn}>
              {item.question && <p className={styles.bubble}>{item.question}</p>}
              {item.answer && (
                <div className={styles.reply}>
                  <span className={styles.agentIcon} aria-hidden="true"><ThunderboltOutlined /></span>
                  <div className={styles.replyBody}>
                    <span>
                      {item.answer.kind === "approval_resumed"
                        ? "运营 Agent · 审批恢复汇报"
                        : "运营 Agent"}
                    </span>
                    <RichMessage text={item.answer.message} />
                  </div>
                </div>
              )}
            </div>
          ))}
          {turn?.question && <p className={styles.bubble}>{turn.question}</p>}
          {pending && (
            <div className={styles.streamReply} role="status">
              <div className={styles.reply}>
                <span className={styles.agentIcon} aria-hidden="true"><ThunderboltOutlined /></span>
                <div className={styles.replyBody}>
                  <span>运营 Agent</span>
                  <RichMessage text={streamText || "已确认店铺与请求，正在按口径调用只读工具分析…"} />
                </div>
              </div>
              <div className={styles.streamBanner}>
                <Spin size="small" />
                <div>
                  <strong>正在生成回答</strong>
                  <span>最终数值以查询结果为准；当前尚无完整结果。</span>
                </div>
              </div>
            </div>
          )}
          {stoppedByUser && !pending && !answer && (
            <Alert
              type="info"
              showIcon
              message="已停止当前回答生成"
              description="当前未产生写操作，您可以修改问题后重新发送。"
            />
          )}
          {failure?.kind === "expired" && <Alert type="warning" showIcon message="登录状态已失效"
            action={<Button onClick={props.onSignIn}>重新登录</Button>} />}
          {failure?.kind === "denied" && <Alert type="warning" showIcon message="没有权限查询当前店铺"
            description={failure.message || "如需访问，请联系组织管理员。"} />}
          {failure?.kind === "unavailable" && (
            <Alert
              type="error"
              showIcon
              message="暂时无法完成查询"
              description={failure.message ? `${failure.message} 问题已保留，可再次发送。` : "问题已保留，可再次发送。"}
            />
          )}
          {actionError && <Alert type="error" showIcon message={actionError} />}
          {answer && <div className={styles.reply} role="status">
            <span className={styles.agentIcon} aria-hidden="true"><ThunderboltOutlined /></span>
            <div className={styles.replyBody}>
              <span>运营 Agent</span>
              <RichMessage text={answer.message} />
            </div>
          </div>}
          {awaitingDate && <Alert type="warning" showIcon message="还缺开始日期"
            description="可输入“11 月 22 日开始”或完整日期，例如 2026-11-22。" />}
          {awaitingRefundDetails && <Alert type="warning" showIcon message="还缺退款金额或原因"
            description="可补充“退 50 元，原因部分商品破损”。" />}
          {awaitingPriceDetails && <Alert type="warning" showIcon message="还缺目标售价或调价原因"
            description="可补充“调到 189 元，原因调整冬季常规售价”。" />}
          {answer?.kind === "promotion_blocked" && <Alert type="warning" showIcon message="商品、库存或排期冲突校验未通过" />}
          {answer?.kind === "refund_blocked" && <Alert type="warning" showIcon message="退款资格或可退余额校验未通过" />}
          {answer?.kind === "price_change_blocked" && <Alert type="warning" showIcon message="商品调价规则校验未通过" />}
          {(promotion?.below_cost || riskWarnings.length > 0) && (
            <Alert
              type="warning"
              showIcon
              message="毛利与价格风险预警"
              description={riskWarnings.join(" ") || "促销价低于商品成本价，存在负毛利风险。"}
            />
          )}
          {answer?.kind === "promotion_preview" && promotion?.starts_at && promotion.ends_at && !submission &&
            <section className={styles.result} aria-labelledby="promotion-heading">
              <div className={styles.resultHeader}>
                <h3 id="promotion-heading">促销执行方案</h3>
                <span className={styles.pill}>{promotion.conflict_check === "clear" ? "待确认送审" : "仅预览"}</span>
              </div>
              <div className={styles.previewBody}>
                <div className={styles.previewBand}>
                  <div><span>后端核算促销价</span><strong>¥{promotion.promotion_price}</strong>
                    <p>原价 ¥{promotion.original_price} · {promotion.discount} 折</p></div>
                  <div><span>活动时段 · {promotion.timezone ?? "Asia/Shanghai"}</span>
                    <p>{localTime(promotion.starts_at)}（含）至 {localTime(promotion.ends_at)}（不含）</p>
                    <p>持续 {promotion.duration_days} 天</p></div>
                </div>
                <p className={styles.previewNote}>
                  {promotion.conflict_check === "clear"
                    ? "排期冲突检查通过（同店同 SKU 0 个重叠活动）。可点击下方按钮或直接回复“确认刚才的方案”提交审批。"
                    : promotion.conflict_check === "conflict"
                      ? `存在排期冲突（重叠活动：${(promotion.conflicting_promotions ?? []).join("、")}）。`
                      : "当前方案仅供预览。"}
                </p>
                {canConfirmPreview && (
                  <div className={styles.submitActions}>
                    <Button type="primary" loading={submittingPlan} onClick={() => { void handleConfirmSubmit() }}>
                      确认并提交审批
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => prefillDraftEdit(
                        `调整 ${promotion.sku_code} 促销方案为 ${promotion.discount} 折、${(promotion.starts_at ?? "").slice(0, 10) || "待定日期"} 开始、持续 ${promotion.duration_days} 天`,
                      )}
                    >
                      修改方案
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => { void submitQuestion("取消当前方案") }}
                    >
                      取消方案
                    </Button>
                  </div>
                )}
              </div>
            </section>}

          {submission && (
            <section className={styles.result} aria-labelledby="submission-heading">
              <div className={styles.resultHeader}>
                <h3 id="submission-heading">{submission.status === "cancelled" ? "审批申请已撤回" : "已提交人工审批"}</h3>
                <span className={styles.pill}>{submission.status === "cancelled" ? "已撤回" : "待审批"}</span>
              </div>
              <dl className={styles.submissionGrid}>
                <div><dt>审批单</dt><dd>{submission.approval_no}</dd></div>
                <div><dt>活动编号</dt><dd>{submission.promotion_no}</dd></div>
                <div><dt>方案版本</dt><dd>V{submission.version}</dd></div>
                <div><dt>活动价</dt><dd>¥{submission.promotion_price}</dd></div>
                <div><dt>适用 SKU</dt><dd>{submission.sku_code}</dd></div>
                <div><dt>活动时段</dt><dd>{localTime(submission.starts_at)} → {localTime(submission.ends_at)}</dd></div>
              </dl>
              <p className={styles.idempotencyHint}>
                {submission.replayed
                  ? "已命中幂等保护，直接返回原审批单，未重复创建活动或审批记录。"
                  : "同一版本重复确认会返回原审批单，不会重复建单。尚未批准或排期。"}
              </p>
              <div className={styles.previewBody} style={{ paddingTop: 0 }}>
                <div className={styles.submitActions}>
                  {submission.status === "pending_approval" && (
                    <Button loading={cancellingPlan} onClick={() => { void handleWithdrawSubmission() }}>
                      撤回申请
                    </Button>
                  )}
                  <Link className={styles.inlineLink} to={`/promotions/${submission.promotion_id}`}>查看活动详情</Link>
                  <Link className={styles.inlineLink} to={`/approvals/${submission.approval_id}`}>查看审批快照</Link>
                  {sessionId !== null && (
                    <Button size="small" icon={<BranchesOutlined />} onClick={() => openCheckpointDrawer()}>
                      查看执行轨迹
                    </Button>
                  )}
                </div>
              </div>
            </section>
          )}

          {answer?.kind === "refund_preview" && refundPreview && !refundSubmission && (
            <section className={styles.result} aria-labelledby="refund-preview-heading">
              <div className={styles.resultHeader}>
                <h3 id="refund-preview-heading">订单退款方案 · {refundPreview.order_no}</h3>
                <span className={styles.pill}>{refundPreview.eligible ? "待确认送审" : "暂不可退"}</span>
              </div>
              <div className={styles.previewBody}>
                <div className={styles.previewBand}>
                  <div>
                    <span>拟申请退款额</span>
                    <strong>¥{refundPreview.proposed_amount}</strong>
                    <p>订单实付 ¥{refundPreview.paid_amount} · 可退上限 ¥{refundPreview.refundable_amount}</p>
                  </div>
                  <div>
                    <span>退款原因与预期结果</span>
                    <p>{refundPreview.reason}</p>
                    <p>预计订单状态 → {refundPreview.projected_order_status}</p>
                  </div>
                </div>
                <p className={styles.previewNote}>
                  确认仅提交退款审批。人工批准后仍会锁定订单行二次复核可退余额与重复退款防护，执行仅发生在本地沙箱。
                </p>
                {canConfirmRefund && (
                  <div className={styles.submitActions}>
                    <Button type="primary" loading={submittingPlan} onClick={() => { void handleConfirmRefundSubmit() }}>
                      确认并提交退款审批
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => prefillDraftEdit(
                        `修改订单 ${refundPreview.order_no} 退款方案：金额 ${refundPreview.proposed_amount} 元，原因：${refundPreview.reason}`,
                      )}
                    >
                      修改方案
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => { void submitQuestion("取消当前方案") }}
                    >
                      取消方案
                    </Button>
                  </div>
                )}
              </div>
            </section>
          )}

          {refundSubmission && (
            <section className={styles.result} aria-labelledby="refund-submission-heading">
              <div className={styles.resultHeader}>
                <h3 id="refund-submission-heading">{refundSubmission.status === "cancelled" ? "退款审批已撤回" : "已提交退款人工审批"}</h3>
                <span className={styles.pill}>{refundSubmission.status === "cancelled" ? "已撤回" : "待审批"}</span>
              </div>
              <dl className={styles.submissionGrid}>
                <div><dt>审批单</dt><dd>{refundSubmission.approval_no}</dd></div>
                <div><dt>退款单号</dt><dd>{refundSubmission.refund_no}</dd></div>
                <div><dt>关联订单</dt><dd>{refundSubmission.order_no}</dd></div>
                <div><dt>申请退款额</dt><dd>¥{refundSubmission.amount}</dd></div>
              </dl>
              <p className={styles.idempotencyHint}>
                {refundSubmission.replayed
                  ? "已命中幂等保护，直接返回原退款审批单，未重复创建申请。"
                  : "同一退款方案重复确认会返回原审批单，不会产生重复在途退款。"}
              </p>
              <div className={styles.previewBody} style={{ paddingTop: 0 }}>
                <div className={styles.submitActions}>
                  {refundSubmission.status === "pending_approval" && (
                    <Button loading={cancellingPlan} onClick={() => { void handleWithdrawRefundSubmission() }}>
                      撤回申请
                    </Button>
                  )}
                  <Link className={styles.inlineLink} to={`/orders/refunds/${refundSubmission.refund_id}`}>查看退款详情</Link>
                  <Link className={styles.inlineLink} to={`/approvals/${refundSubmission.approval_id}`}>查看审批快照</Link>
                  {sessionId !== null && (
                    <Button size="small" icon={<BranchesOutlined />} onClick={() => openCheckpointDrawer()}>
                      查看执行轨迹
                    </Button>
                  )}
                </div>
              </div>
            </section>
          )}

          {answer?.kind === "price_change_preview" && pricePreview && !priceSubmission && (
            <section className={styles.result} aria-labelledby="price-preview-heading">
              <div className={styles.resultHeader}>
                <h3 id="price-preview-heading">{pricePreview.sku_code} 调价方案</h3>
                <span className={styles.pill}>{pricePreview.eligible ? "待运营确认" : "不可提交"}</span>
              </div>
              <div className={styles.previewBody}>
                <div className={styles.previewBand}>
                  <div>
                    <span>当前售价 → 拟调整售价</span>
                    <strong>¥{pricePreview.proposed_price}</strong>
                    <p>
                      原价 ¥{pricePreview.current_price} · 变动 {Number(pricePreview.change_amount) >= 0 ? "+" : ""}
                      ¥{pricePreview.change_amount}（{Number(pricePreview.change_pct) >= 0 ? "+" : ""}
                      {pricePreview.change_pct}%）
                    </p>
                  </div>
                  <div>
                    <span>调价原因与风控基线</span>
                    <p>{pricePreview.reason}</p>
                    <p>商品成本 ¥{pricePreview.cost_price} · 状态在售</p>
                  </div>
                </div>
                <p className={styles.previewNote}>
                  确认仅提交调价审批。批准后业务服务会重新核验 SKU 与当前售价，不会在对话内直接改价。
                </p>
                {canConfirmPrice && (
                  <div className={styles.submitActions}>
                    <Button type="primary" loading={submittingPlan} onClick={() => { void handleConfirmPriceChangeSubmit() }}>
                      确认并提交调价审批
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => prefillDraftEdit(
                        `把 ${pricePreview.sku_code} 售价调整为 ${pricePreview.proposed_price} 元，原因：${pricePreview.reason}`,
                      )}
                    >
                      修改方案
                    </Button>
                    <Button
                      disabled={pending || submittingPlan}
                      onClick={() => { void submitQuestion("取消当前方案") }}
                    >
                      取消方案
                    </Button>
                  </div>
                )}
              </div>
            </section>
          )}

          {priceSubmission && (
            <section className={styles.result} aria-labelledby="price-submission-heading">
              <div className={styles.resultHeader}>
                <h3 id="price-submission-heading">{priceSubmission.status === "cancelled" ? "调价审批已撤回" : "已提交调价人工审批"}</h3>
                <span className={styles.pill}>{priceSubmission.status === "cancelled" ? "已撤回" : "待审批"}</span>
              </div>
              <dl className={styles.submissionGrid}>
                <div><dt>审批单</dt><dd>{priceSubmission.approval_no}</dd></div>
                <div><dt>调价单号</dt><dd>{priceSubmission.request_no}</dd></div>
                <div><dt>适用 SKU</dt><dd>{priceSubmission.sku_code}</dd></div>
                <div><dt>调价区间</dt><dd>¥{priceSubmission.old_price} → ¥{priceSubmission.new_price}</dd></div>
              </dl>
              <p className={styles.idempotencyHint}>
                {priceSubmission.replayed
                  ? "已命中幂等保护，直接返回原调价审批单，未重复创建申请。"
                  : "同一调价方案重复确认会返回原审批单，批准前商品售价保持不变。"}
              </p>
              <div className={styles.previewBody} style={{ paddingTop: 0 }}>
                <div className={styles.submitActions}>
                  {priceSubmission.status === "pending_approval" && (
                    <Button loading={cancellingPlan} onClick={() => { void handleWithdrawPriceChangeSubmission() }}>
                      撤回申请
                    </Button>
                  )}
                  <Link className={styles.inlineLink} to={`/catalog/price-changes/${priceSubmission.request_id}`}>查看调价详情</Link>
                  <Link className={styles.inlineLink} to={`/approvals/${priceSubmission.approval_id}`}>查看审批快照</Link>
                  {sessionId !== null && (
                    <Button size="small" icon={<BranchesOutlined />} onClick={() => openCheckpointDrawer()}>
                      查看执行轨迹
                    </Button>
                  )}
                </div>
              </div>
            </section>
          )}

          {answer?.kind === "approval_resumed" && approvalResolution && (
            <section className={styles.result} aria-labelledby="approval-resumed-heading">
              <div className={styles.resultHeader}>
                <h3 id="approval-resumed-heading">审批结果自动恢复卡片</h3>
                <span
                  className={
                    approvalResolution.decision === "approved"
                      ? styles.pillApproved
                      : styles.pillRejected
                  }
                >
                  {approvalResolution.decision === "approved" ? "审批通过已恢复" : "审批已驳回"}
                </span>
              </div>
              <dl className={styles.submissionGrid}>
                <div><dt>审批单</dt><dd>{approvalResolution.approval_no}</dd></div>
                <div><dt>关联单据</dt><dd>{resourceTypeLabel(approvalResolution.resource_type)} · {approvalResolution.resource_no}</dd></div>
                <div><dt>审批人</dt><dd>{approvalResolution.approver_name}</dd></div>
                <div><dt>恢复时间</dt><dd>{formatSessionTime(approvalResolution.resumed_at)}</dd></div>
                {approvalResolution.job_no && (
                  <div><dt>后台任务</dt><dd>{approvalResolution.job_no}</dd></div>
                )}
                <div><dt>工作流线程</dt><dd className={styles.monoCode}>{approvalResolution.thread_id}</dd></div>
              </dl>
              {approvalResolution.decision_comment && (
                <p className={styles.idempotencyHint}>
                  审批意见：{approvalResolution.decision_comment}
                </p>
              )}
              <div className={styles.previewBody} style={{ paddingTop: 0 }}>
                <div className={styles.submitActions}>
                  <Link className={styles.inlineLink} to={`/approvals/${approvalResolution.approval_id}`}>
                    查看审批详情
                  </Link>
                  {approvalResolution.job_no && (
                    <Link className={styles.inlineLink} to="/jobs">查看任务中心</Link>
                  )}
                  {sessionId !== null && (
                    <Button size="small" icon={<BranchesOutlined />} onClick={() => openCheckpointDrawer()}>
                      查看执行轨迹
                    </Button>
                  )}
                </div>
              </div>
            </section>
          )}

          {answer?.kind === "order_info" && orderResult && (
            <>
              <section className={styles.result} aria-labelledby="order-diag-heading">
                <div className={styles.resultHeader}>
                  <h3 id="order-diag-heading">
                    {orderResult.mode === "detail" ? "订单售后诊断" : "异常订单与处理建议"}
                  </h3>
                  <span className={styles.pill}>{orderResult.items.length} 笔订单</span>
                </div>
                <div className={styles.previewBody}>
                  {orderResult.items.length === 0 ? (
                    <p className={styles.previewNote}>当前店铺暂未发现待处理异常订单。</p>
                  ) : (
                    <ul className={styles.diagList}>
                      {orderResult.items.map(item => (
                        <li key={item.order_id} className={styles.diagItem}>
                          <div className={styles.diagTop}>
                            <strong>{item.order_no}</strong>
                            <span>实付 ¥{item.paid_amount} · 可退 ¥{item.refundable_amount}</span>
                          </div>
                          <p>{item.exception_note ?? (item.can_refund ? "满足退款资格，可直接评估发起退款。" : item.refund_block_reason)}</p>
                          <div className={styles.submitActions} style={{ marginTop: 6 }}>
                            <Link className={styles.inlineLink} to={`/orders/${item.order_id}`}>查看订单详情</Link>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
              <p className={styles.readOnly}><CheckOutlined aria-hidden="true" /> 仅只读查询与诊断；未修改库存、订单履约状态或发起退款。</p>
            </>
          )}

          {answer?.kind === "sales" && sales && <>
            <div className={styles.result}>
              <div className={styles.resultHeader}><h3>查询结果</h3><span className={styles.pill}>支付件数</span></div>
              <div className={styles.resultBody}>
                <strong>{sales.units_sold} 件</strong>
                <p>{period(sales)} · {sales.timezone}</p>
              </div>
            </div>
            <p className={styles.readOnly}><CheckOutlined aria-hidden="true" /> 仅查询销量；未创建促销、审批单或执行任务。</p>
          </>}

          {answer?.kind === "analytics_report" && researchReport && (
            <>
              <section className={styles.result} aria-labelledby="research-report-heading">
                <div className={styles.resultHeader}>
                  <h3 id="research-report-heading">{researchReport.headline}</h3>
                  <div className={styles.headerPills}>
                    {researchReport.orchestration_mode === "supervisor" && (
                      <span className={styles.pillApproved}>Supervisor 多 Agent 协作</span>
                    )}
                    {researchReport.data_window && (
                      <span className={styles.pill}>{researchReport.data_window}</span>
                    )}
                  </div>
                </div>
                <div className={styles.previewBody}>
                  {researchReport.orchestration_mode === "supervisor" &&
                    researchReport.delegated_agents &&
                    researchReport.delegated_agents.length > 0 && (
                      <div className={styles.supervisorRow} aria-label="协作专家子图">
                        <span className={styles.supervisorLabel}>委派子图：</span>
                        {researchReport.delegated_agents.map(agentName => (
                          <span key={agentName} className={styles.supervisorChip}>
                            {agentName}
                          </span>
                        ))}
                      </div>
                    )}
                  <div className={styles.researchSection}>
                    <h4>数据库事实</h4>
                    <ul className={styles.researchList}>
                      {researchReport.facts.map((fact, idx) => (
                        <li key={idx}>{fact}</li>
                      ))}
                    </ul>
                  </div>
                  {researchReport.suggestions.length > 0 && (
                    <div className={styles.researchAdvice}>
                      <h4>运营建议（非自动执行）</h4>
                      <ul className={styles.researchList}>
                        {researchReport.suggestions.map((item, idx) => (
                          <li key={idx}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {orderResult && orderResult.items.length > 0 && (
                    <div className={styles.researchSection}>
                      <h4>关联异常订单诊断（{orderResult.items.length} 笔）</h4>
                      <ul className={styles.diagList}>
                        {orderResult.items.map(item => (
                          <li key={item.order_id} className={styles.diagItem}>
                            <div className={styles.diagTop}>
                              <strong>{item.order_no}</strong>
                              <span>实付 ¥{item.paid_amount} · 可退 ¥{item.refundable_amount}</span>
                            </div>
                            <p>{item.exception_note ?? (item.can_refund ? "满足退款资格，可直接评估发起退款。" : item.refund_block_reason)}</p>
                            <div className={styles.submitActions} style={{ marginTop: 6 }}>
                              <Link className={styles.inlineLink} to={`/orders/${item.order_id}`}>查看订单详情</Link>
                            </div>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {knowledgeResult && knowledgeResult.citations.length > 0 && (
                    <div className={styles.researchSection}>
                      <h4>命中规则引用（{knowledgeResult.citations.length} 条）</h4>
                      <ul className={styles.citationList}>
                        {knowledgeResult.citations.map(item => (
                          <li key={item.chunk_id} className={styles.diagItem}>
                            <div className={styles.diagTop}>
                              <strong>《{item.title}》</strong>
                              <span>{item.doc_no} · V{item.document_version}</span>
                            </div>
                            <p>{item.section_title} · {item.page_label}：{item.excerpt}</p>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {researchReport.action_hints && researchReport.action_hints.length > 0 && (
                    <div className={styles.actionHintRow} role="group" aria-label="快捷行动草案">
                      {researchReport.action_hints.map((hint, idx) => (
                        hint.action_type === "restock_view" && hint.target_route ? (
                          <Link
                            key={`${hint.action_type}-${hint.sku_code}-${idx}`}
                            className={styles.inlineLink}
                            to={hint.target_route}
                          >
                            {hint.label}
                          </Link>
                        ) : (
                          <Button
                            key={`${hint.action_type}-${hint.sku_code}-${idx}`}
                            size="small"
                            disabled={pending || crossShopActive}
                            onClick={() => {
                              if (hint.prompt) {
                                void submitQuestion(hint.prompt)
                              }
                            }}
                          >
                            {hint.label}
                          </Button>
                        )
                      ))}
                    </div>
                  )}
                  {researchReport.tool_traces.length > 0 && (
                    <div className={styles.tracePills}>
                      {researchReport.tool_traces.map((trace, idx) => (
                        <span key={`${trace.tool_name}-${idx}`} className={styles.traceTag}>
                          {trace.label} · {trace.duration_ms} ms
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </section>
              <p className={styles.readOnly}>
                <CheckOutlined aria-hidden="true" /> {researchReport.isolation_notice}
              </p>
            </>
          )}

          {answer?.kind === "knowledge_qa" && knowledgeResult && (
            <>
              <section className={styles.result} aria-labelledby="citations-heading">
                <div className={styles.resultHeader}>
                  <h3 id="citations-heading">引用来源</h3>
                  <span className={styles.pill}>{citations.length} 条引用</span>
                </div>
                <div className={styles.previewBody}>
                  {citations.length === 0 ? (
                    <p className={styles.previewNote}>当前知识库中未命中当前角色权限可见的已索引规则条款。</p>
                  ) : (
                    <ul className={styles.citationList}>
                      {citations.map((item, idx) => (
                        <li key={item.chunk_id}>
                          <button
                            type="button"
                            className={`${styles.citationBtn} ${idx === selectedCitationIdx ? styles.citationBtnActive : ""}`}
                            onClick={() => setSelectedCitationIdx(idx)}
                          >
                            <span className={styles.citationBadge} aria-hidden="true"><FileTextOutlined /></span>
                            <div>
                              <div className={styles.citationTitle}>《{item.title}》</div>
                              <div className={styles.citationSub}>
                                {item.doc_no} · V{item.document_version} · {item.section_title} · {item.page_label}
                              </div>
                            </div>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
              <p className={styles.readOnly}>
                <CheckOutlined aria-hidden="true" /> {knowledgeResult.isolation_notice}
              </p>
            </>
          )}
        </div>
        <form className={styles.composer} onSubmit={submit}>
          <Input
            aria-label="输入查数问题"
            placeholder={
              pending
                ? "等待当前回答完成…"
                : awaitingFollowUp === "promotion"
                  ? "输入活动开始日期…"
                  : awaitingFollowUp === "refund"
                    ? "补充退款金额与原因…"
                    : awaitingFollowUp === "price_change"
                      ? "补充目标售价与调价原因…"
                      : canConfirmPreview || canConfirmRefund || canConfirmPrice
                        ? "输入“确认刚才的方案”提交审批，或继续提问…"
                        : "询查销量、经营周转、促销、调价、退款或规则…"
            }
            maxLength={500}
            value={message}
            disabled={pending}
            onChange={event => setMessage(event.target.value)}
          />
          {pending ? (
            <Button onClick={handleStopGeneration} aria-label="停止生成">停止生成</Button>
          ) : (
            <Button type="primary" htmlType="submit" icon={<ArrowUpOutlined aria-hidden="true" />}
              disabled={!message.trim()} aria-label="发送">发送</Button>
          )}
        </form>
      </section>

      <div className={styles.sideColumn}>
        {(pending || streamSteps.length > 0) && (
          <section className={styles.progressCard} aria-labelledby="stream-progress-heading">
            <header className={styles.panelHeader}>
              <h2 id="stream-progress-heading">只读查询进度</h2>
              <span className={styles.pill}>{pending ? "查询中" : `共 ${streamSteps.length} 步`}</span>
            </header>
            <ol className={styles.progressSteps}>
              {(streamSteps.length > 0
                ? streamSteps
                : [{ step: "context", title: "确认店铺与请求", detail: shopName, status: "running" as const }]
              ).map((item, idx) => {
                const done = item.status === "done"
                const current = item.status === "running"
                return (
                  <li
                    key={`${item.step}-${item.tool_name ?? idx}`}
                    className={`${styles.progressStep} ${done ? styles.stepDone : current ? styles.stepCurrent : ""}`}
                  >
                    <span className={styles.progressDot}>{done ? "✓" : idx + 1}</span>
                    <div className={styles.stepContent}>
                      <span>{item.title}</span>
                      {item.detail && <small>{item.detail}</small>}
                    </div>
                  </li>
                )
              })}
            </ol>
          </section>
        )}

        {answer?.kind === "knowledge_qa" && knowledgeResult ? (
          <aside className={styles.facts} aria-labelledby="knowledge-citation-preview">
            <header className={styles.panelHeader}>
              <h2 id="knowledge-citation-preview">引用预览</h2>
              <span className={styles.pill}>规则来源</span>
            </header>
            {selectedCitation ? (
              <dl>
                <div>
                  <dt>{selectedCitation.title} · {selectedCitation.section_title}</dt>
                  <dd><p className={styles.previewQuote}>{selectedCitation.content}</p></dd>
                </div>
                <div>
                  <dt>文档版本</dt>
                  <dd>V{selectedCitation.document_version}（{selectedCitation.doc_no}）</dd>
                </div>
                <div>
                  <dt>引用位置</dt>
                  <dd>{selectedCitation.page_label} · {selectedCitation.section_title}</dd>
                </div>
                <div>
                  <dt>文档权限</dt>
                  <dd>{selectedCitation.visibility_label}</dd>
                </div>
                <div>
                  <dt>混合检索口径</dt>
                  <dd>
                    向量 {knowledgeResult.vector_candidates} / 词法 {knowledgeResult.lexical_candidates}
                    {knowledgeResult.rerank_degraded ? " · Rerank 已降级 RRF" : ` · ${knowledgeResult.rerank_model ?? "RRF"}`}
                  </dd>
                </div>
              </dl>
            ) : (
              <div className={styles.previewBody}>
                <p className={styles.previewNote}>暂无可用引用片段。</p>
              </div>
            )}
          </aside>
        ) : (
        <>
        {(approvalResolution || promotion || submission || refundPreview || refundSubmission || pricePreview || priceSubmission) && (
          <section className={styles.progressCard} aria-labelledby="progress-heading">
            <header className={styles.panelHeader}>
              <h2 id="progress-heading">任务进度</h2>
              {answer?.task_id && <span className={styles.pill}>T-{answer.task_id}</span>}
            </header>
            <ol className={styles.progressSteps}>
              {(refundPreview || refundSubmission || approvalResolution?.resource_type === "refund"
                ? [
                    "核验订单与可退余额",
                    "生成退款申请方案",
                    "运营确认并提交审批",
                    "等待人工审批",
                    "复核余额并沙箱执行",
                  ]
                : pricePreview || priceSubmission || approvalResolution?.resource_type === "price_change"
                  ? [
                      "读取当前售价与成本",
                      "生成商品调价方案",
                      "运营确认并提交审批",
                      "等待人工审批",
                      "复核原价并更新售价",
                    ]
                  : [
                      "查询业务数据",
                      "生成结构化方案",
                      "运营确认并提交",
                      "等待人工审批",
                      "业务复核与排期",
                    ]
              ).map((label, idx) => {
                const done = idx < progressStage
                const current = idx === progressStage
                return (
                  <li
                    key={label}
                    className={`${styles.progressStep} ${done ? styles.stepDone : current ? styles.stepCurrent : ""}`}
                  >
                    <span className={styles.progressDot}>{done ? "✓" : idx + 1}</span>
                    <span>{label}</span>
                  </li>
                )
              })}
            </ol>
          </section>
        )}

        <aside className={styles.facts} aria-labelledby="facts-heading">
          <header className={styles.panelHeader}><h2 id="facts-heading">数据库事实</h2><span className={styles.pill}>只读</span></header>
          <dl>
            <div>
              <dt>统计对象</dt>
              <dd>
                {shopName}
                {(approvalResolution || promotion || sales || submission || refundPreview || refundSubmission || pricePreview || priceSubmission)
                  && ` · ${approvalResolution?.resource_no ?? submission?.sku_code ?? promotion?.sku_code ?? priceSubmission?.sku_code ?? pricePreview?.sku_code ?? sales?.sku_code ?? refundSubmission?.order_no ?? refundPreview?.order_no}`}
              </dd>
            </div>
            {approvalResolution ? (
              <>
                <div><dt>审批单号</dt><dd>{approvalResolution.approval_no}</dd></div>
                <div>
                  <dt>审批裁决</dt>
                  <dd>
                    {approvalResolution.decision === "approved" ? "通过" : "驳回"} · {approvalResolution.approver_name}
                  </dd>
                </div>
                <div><dt>执行状态</dt><dd>{approvalResolution.execution_message}</dd></div>
              </>
            ) : pricePreview || priceSubmission ? (
              <>
                {pricePreview && (
                  <>
                    <div><dt>当前状态</dt><dd>在售 · ¥{pricePreview.current_price}（成本 ¥{pricePreview.cost_price}）</dd></div>
                    {pricePreview.last_old_price && pricePreview.last_new_price && (
                      <div><dt>上次调价</dt><dd>¥{pricePreview.last_old_price} → ¥{pricePreview.last_new_price}</dd></div>
                    )}
                  </>
                )}
                <div><dt>查询工具</dt><dd>{answer?.tool_calls ? `调价预览工具 · 已调用 ${answer.tool_calls} 次` : "尚未完成查询"}</dd></div>
              </>
            ) : refundPreview || refundSubmission ? (
              <>
                {refundPreview && (
                  <>
                    <div><dt>订单实付</dt><dd>¥{refundPreview.paid_amount}</dd></div>
                    <div><dt>已成功退款 / 在途</dt><dd>¥{refundPreview.refunded_amount} / ¥{refundPreview.in_flight_amount}</dd></div>
                    <div><dt>当前可退上限</dt><dd>¥{refundPreview.refundable_amount}</dd></div>
                  </>
                )}
                <div><dt>查询工具</dt><dd>{answer?.tool_calls ? `退款校验工具 · 已调用 ${answer.tool_calls} 次` : "尚未完成查询"}</dd></div>
              </>
            ) : researchReport ? (
              <>
                {researchReport.orchestration_mode === "supervisor" && researchReport.delegated_agents && (
                  <div><dt>协同编排</dt><dd>{researchReport.delegated_agents.join(" + ")}</dd></div>
                )}
                <div><dt>分析窗口</dt><dd>{researchReport.data_window ?? "本店当前窗口"}</dd></div>
                <div><dt>统计口径</dt><dd>{researchReport.methodology}</dd></div>
                {orderResult && (
                  <div><dt>售后订单</dt><dd>命中 {orderResult.items.length} 笔</dd></div>
                )}
                {knowledgeResult && (
                  <div><dt>命中规则</dt><dd>{knowledgeResult.citations.length} 条条款引用</dd></div>
                )}
                <div>
                  <dt>多步只读工具</dt>
                  <dd>
                    {researchReport.tool_traces.length > 0
                      ? researchReport.tool_traces.map(t => `${t.label}（${t.duration_ms} ms）`).join(" → ")
                      : `已调用 ${answer?.tool_calls ?? 0} 次`}
                  </dd>
                </div>
              </>
            ) : orderResult ? (
              <>
                <div><dt>命中订单数</dt><dd>{orderResult.items.length} 笔</dd></div>
                <div><dt>查询工具</dt><dd>{answer?.tool_calls ? `订单只读诊断工具 · 仅调用 ${answer.tool_calls} 次` : "尚未完成查询"}</dd></div>
              </>
            ) : (
              <>
                <div><dt>统计区间</dt><dd>{sales ? period(sales) : "查询成功后显示"}</dd>
                  {sales && <dd className={styles.demoDate}>沙箱业务日：{sales.end_date}（固定）</dd>}</div>
                <div><dt>统计口径</dt><dd>{basis}</dd></div>
                {promotion ? <>
                  <div><dt>近 7 日销量</dt><dd>{sales ? `${sales.units_sold} 件` : "暂无统计"}</dd></div>
                  <div><dt>库存快照</dt><dd>{promotion.available_qty === null ? "未记录" : `可售 ${promotion.available_qty} 件`} · 门槛 {promotion.minimum_qty} 件</dd></div>
                  <div><dt>当前售价</dt><dd>¥{promotion.original_price}{promotion.cost_price ? `（成本 ¥${promotion.cost_price}）` : ""}</dd></div>
                  <div><dt>查询工具</dt><dd>{answer?.tool_calls ? `受控业务工具 · 已调用 ${answer.tool_calls} 次` : "尚未完成查询"}</dd></div>
                </> : <div><dt>查询工具</dt><dd>{answer?.tool_calls ? `${submission ? "审批提交工具" : "销量查询"} · 仅调用 ${answer.tool_calls} 次` : "尚未完成查询"}</dd></div>}
              </>
            )}
          </dl>
        </aside>
        </>
        )}
      </div>
    </div>

    <Drawer
      title={`历史会话 · ${shopName}`}
      placement="right"
      width={440}
      open={historyOpen}
      onClose={() => {
        setHistoryOpen(false)
        setEditingSessionId(null)
      }}
      extra={
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => {
            reset()
            setHistoryOpen(false)
          }}
        >
          新建会话
        </Button>
      }
    >
      {sessionsError && <Alert type="error" showIcon message={sessionsError} style={{ marginBottom: 12 }} />}
      {sessionsLoading ? (
        <div className={styles.drawerLoading}>
          <Spin size="small" />
          <span>正在加载历史会话…</span>
        </div>
      ) : sessionList.length === 0 ? (
        <Empty description="当前店铺暂无历史会话" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <ul className={styles.sessionList}>
          {sessionList.map(item => {
            const isActive = item.id === sessionId
            const statusText = sessionStatusLabel(item)
            const isEditing = editingSessionId === item.id
            const isMutating = mutatingSessionId === item.id
            return (
              <li
                key={item.id}
                className={`${styles.sessionCard} ${isActive ? styles.sessionCardActive : ""}`}
              >
                {isEditing ? (
                  <div className={styles.sessionRenameRow}>
                    <Input
                      aria-label="编辑会话标题"
                      value={editingTitle}
                      maxLength={100}
                      disabled={isMutating}
                      onChange={e => setEditingTitle(e.target.value)}
                      onPressEnter={() => { void handleSaveRename(item.id) }}
                    />
                    <Button
                      size="small"
                      type="primary"
                      aria-label="保存"
                      loading={isMutating}
                      onClick={() => { void handleSaveRename(item.id) }}
                    >
                      保存
                    </Button>
                    <Button
                      size="small"
                      aria-label="取消"
                      disabled={isMutating}
                      onClick={() => setEditingSessionId(null)}
                    >
                      取消
                    </Button>
                  </div>
                ) : (
                  <>
                    <button
                      type="button"
                      className={styles.sessionSelectBtn}
                      onClick={() => { void restoreSession(item.id, true) }}
                    >
                      <div className={styles.sessionCardTop}>
                        <strong>{item.title}</strong>
                        {statusText && <span className={styles.pill}>{statusText}</span>}
                      </div>
                      <div className={styles.sessionMeta}>
                        <span>
                          {item.message_count} 条消息
                          {item.memory_summary
                            ? ` · 已压缩 ${item.memory_summary.summarized_message_count} 条`
                            : ""}
                        </span>
                        <span>更新于 {formatSessionTime(item.updated_at)}</span>
                      </div>
                    </button>
                    <div className={styles.sessionActions}>
                      <Button
                        size="small"
                        type="text"
                        icon={<EditOutlined />}
                        aria-label={`重命名会话 ${item.title}`}
                        disabled={isMutating}
                        onClick={() => {
                          setEditingSessionId(item.id)
                          setEditingTitle(item.title)
                        }}
                      >
                        重命名
                      </Button>
                      <Button
                        size="small"
                        type="text"
                        danger
                        icon={<DeleteOutlined />}
                        aria-label={`删除会话 ${item.title}`}
                        loading={isMutating}
                        onClick={() => { void handleDeleteSession(item.id) }}
                      >
                        删除
                      </Button>
                    </div>
                  </>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </Drawer>

    <Drawer
      title={`LangGraph 执行轨迹${sessionId ? ` · 会话 #${sessionId}` : ""}`}
      placement="right"
      width={500}
      open={traceOpen}
      onClose={() => setTraceOpen(false)}
      extra={
        sessionId !== null && (
          <Button
            size="small"
            icon={<ReloadOutlined />}
            aria-label="刷新执行轨迹"
            loading={traceLoading}
            onClick={() => { void loadSessionCheckpoints(sessionId) }}
          >
            刷新
          </Button>
        )
      }
    >
      {traceError && <Alert type="error" showIcon message={traceError} style={{ marginBottom: 12 }} />}
      {traceLoading ? (
        <div className={styles.drawerLoading}>
          <Spin size="small" />
          <span>正在读取 PostgreSQL Checkpoint 快照…</span>
        </div>
      ) : !checkpointData ? (
        <Empty description="暂无执行轨迹快照" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <div className={styles.traceContainer}>
          <section className={styles.traceSection} aria-labelledby="trace-hitl-heading">
            <div className={styles.traceSectionHeader}>
              <h3 id="trace-hitl-heading">人机协同审批断点（interrupt）</h3>
              <span className={styles.pill}>{checkpointData.approval_workflows.length} 条工作流</span>
            </div>
            {checkpointData.approval_workflows.length === 0 ? (
              <p className={styles.traceEmptyNote}>当前会话尚未触发人工审批挂起工作流。</p>
            ) : (
              <ul className={styles.traceList}>
                {checkpointData.approval_workflows.map(wf => (
                  <li key={wf.thread_id} className={styles.traceCard}>
                    <div className={styles.traceCardTop}>
                      <strong>{wf.approval_no} · {resourceTypeLabel(wf.resource_type)}</strong>
                      <span
                        className={
                          wf.status === "resumed_approved"
                            ? styles.pillApproved
                            : wf.status === "resumed_rejected"
                              ? styles.pillRejected
                              : styles.pill
                        }
                      >
                        {workflowStatusLabel(wf.status)}
                      </span>
                    </div>
                    <div className={styles.traceMetaRow}>
                      <span className={styles.monoCode}>{wf.thread_id}</span>
                      <span>创建于 {formatSessionTime(wf.created_at)}</span>
                    </div>
                    {wf.resumed_at && (
                      <div className={styles.traceMetaRow}>
                        <span>恢复于 {formatSessionTime(wf.resumed_at)}</span>
                        {wf.resume_payload && typeof wf.resume_payload.approver_name === "string" && (
                          <span>审批人：{wf.resume_payload.approver_name}</span>
                        )}
                      </div>
                    )}
                    {wf.history.length > 0 && (
                      <ol className={styles.snapshotMiniList}>
                        {wf.history.map(stepItem => (
                          <li key={stepItem.checkpoint_id} className={styles.snapshotMiniItem}>
                            <span>
                              Step {stepItem.step ?? "-"} · {stepItem.source ?? "loop"}
                              {stepItem.interrupted ? " · 中断挂起" : ""}
                              {stepItem.next_nodes.length > 0 ? ` → [${stepItem.next_nodes.join(", ")}]` : " → 完成"}
                            </span>
                            <small>{formatSessionTime(stepItem.created_at)}</small>
                          </li>
                        ))}
                      </ol>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className={styles.traceSection} aria-labelledby="trace-main-heading">
            <div className={styles.traceSectionHeader}>
              <h3 id="trace-main-heading">主对话图状态快照（State History）</h3>
              <span className={styles.pill}>{checkpointData.main_history.length} 个快照</span>
            </div>
            <p className={styles.traceThreadHint}>
              线程：<span className={styles.monoCode}>{checkpointData.main_thread_id}</span>
            </p>
            {checkpointData.main_history.length === 0 ? (
              <p className={styles.traceEmptyNote}>当前会话主图暂无持久化状态快照。</p>
            ) : (
              <ul className={styles.traceList}>
                {checkpointData.main_history.map(item => (
                  <li key={item.checkpoint_id} className={styles.traceCard}>
                    <div className={styles.traceCardTop}>
                      <strong>Step {item.step ?? "-"} · {item.source ?? "loop"}</strong>
                      <span className={styles.traceTag}>
                        {item.next_nodes.length > 0 ? `待执行: ${item.next_nodes.join(", ")}` : "已结束"}
                      </span>
                    </div>
                    <div className={styles.traceMetaRow}>
                      <span className={styles.monoCode}>{item.checkpoint_id.slice(0, 14)}…</span>
                      <span>{formatSessionTime(item.created_at)}</span>
                    </div>
                    {item.writes_keys.length > 0 && (
                      <div className={styles.tracePills} style={{ marginTop: 4 }}>
                        {item.writes_keys.map(k => (
                          <span key={k} className={styles.traceTag}>{k}</span>
                        ))}
                      </div>
                    )}
                    {Object.keys(item.state_preview).length > 0 && (
                      <div className={styles.tracePreviewBox}>
                        {Object.entries(item.state_preview).map(([k, v]) => (
                          <span key={k}>{k}: {String(v)}</span>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </Drawer>
  </main>
}
