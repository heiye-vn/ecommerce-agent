import { QueryClient, useQuery } from "@tanstack/react-query"

import type { ApiAuthProps, ShopReadProps } from "../auth"
import { fetchApiJson, fetchShopJson } from "./client"

export type CatalogSku = {
  sku_id?: number
  product_id?: number
  spu_code?: string
  sku_code: string
  product_name: string
  category: string
  spec?: string | null
  status: string
  cost?: string
  current_price: string
  available_qty: number | null
  reserved_qty: number | null
}

export type SkuPromotionBrief = {
  id: number
  promotion_no: string
  name: string
  version: number
  status: string
  promotion_price: string
  starts_at: string
  ends_at: string
}

export type CatalogCheckItem = {
  title: string
  detail: string
  ok: boolean
}

export type CatalogSkuDetail = CatalogSku & {
  sku_id: number
  product_id: number
  spu_code: string
  cost: string
  shop_id: number
  shop_name: string
  timezone: string
  sales_7d_units: number
  sales_start_date: string | null
  sales_end_date: string | null
  last_price_changed_at: string | null
  last_inventory_synced_at: string | null
  checks: CatalogCheckItem[]
  promotions: SkuPromotionBrief[]
}

export type CatalogSkuUpdateRequest = {
  product_name: string
  category: string
  spec?: string | null
  status: "active" | "inactive"
}

export type WorkspaceSearchItem = {
  kind: "sku" | "order" | "promotion" | "approval" | "job"
  id: number
  code: string
  title: string
  subtitle: string
  status: string
  path: string
}

export type WorkspaceSearchResponse = {
  query: string
  items: WorkspaceSearchItem[]
}

export type OrderRefundBrief = {
  id: number
  refund_no: string
  amount: string
  reason: string
  status: string
  failure_reason?: string | null
  created_at: string
}

export type OrderEventItem = {
  title: string
  detail: string
  status: "done" | "active" | "warning"
  created_at: string
}

export type OrderSummary = {
  id: number
  order_no: string
  status: string
  fulfillment_status?: string
  aftersales_status?: string
  exception_type?: string | null
  exception_note?: string | null
  paid_amount: string
  refunded_amount?: string
  in_flight_refund_amount?: string
  paid_at: string | null
  created_at: string
  sku_codes: string[]
  quantity: number
}

export type OrderLine = {
  id: number
  sku_code: string
  product_name: string
  quantity: number
  unit_price: string
  paid_amount: string
}

export type OrderDetail = OrderSummary & {
  items: OrderLine[]
  refundable_amount?: string
  can_refund?: boolean
  refund_block_reason?: string | null
  refunds?: OrderRefundBrief[]
  events?: OrderEventItem[]
}

export type RefundStatus =
  | "pending_approval"
  | "approved"
  | "processing"
  | "succeeded"
  | "rejected"
  | "cancelled"
  | "failed"

export type RefundSummary = {
  id: number
  refund_no: string
  order_id: number
  order_no: string
  order_status: string
  order_paid_amount: string
  amount: string
  reason: string
  status: RefundStatus
  requester_id: number
  requester_name: string
  failure_reason: string | null
  processed_at: string | null
  approval_id: number | null
  approval_no: string | null
  approval_status: string | null
  created_at: string
  updated_at: string
}

export type RefundDetail = RefundSummary & {
  refunded_amount: string
  refundable_amount: string
  job_id: number | null
  job_no: string | null
  job_status: string | null
  audit_logs: AuditLogEntry[]
}

export type RefundSubmitResponse = {
  refund_id: number
  refund_no: string
  order_id: number
  order_no: string
  amount: string
  status: RefundStatus
  approval_id: number
  approval_no: string
  approval_status: string
  replayed: boolean
  message: string
}

export type InventoryMovementType =
  | "opening_balance"
  | "reserve"
  | "release"
  | "fulfill"
  | "restock"
  | "adjust"

export type InventoryMutationType = "reserve" | "release" | "fulfill" | "restock"

export type InventorySnapshot = {
  sku_id: number
  sku_code: string
  product_name: string
  category: string
  status: string
  available_qty: number | null
  reserved_qty: number | null
  total_qty: number | null
  version: number | null
  low_stock: boolean
  low_stock_threshold: number
}

export type InventoryOverviewResponse = {
  low_stock_threshold: number
  low_stock_count: number
  items: InventorySnapshot[]
}

export type InventoryMovementItem = {
  id: number
  sku_id: number
  sku_code: string
  product_name: string
  movement_type: InventoryMovementType
  quantity: number
  available_delta: number
  reserved_delta: number
  before_available: number | null
  after_available: number | null
  before_reserved: number | null
  after_reserved: number | null
  reference_id: string
  note: string | null
  actor_id: number | null
  actor_name: string | null
  created_at: string
}

export type InventoryMovementMutationResponse = {
  snapshot: InventorySnapshot
  movement: InventoryMovementItem
  replayed: boolean
  message: string
}

export type PromotionStatus =
  | "draft"
  | "pending_approval"
  | "approved"
  | "scheduled"
  | "active"
  | "completed"
  | "rejected"
  | "cancelled"
  | "failed"

export type PromotionPreviewCheckRequest = {
  sku_code: string
  discount: string
  start_date: string
  duration_days: number
  exclude_promotion_id?: number
}

export type PromotionPreviewCheckResponse = {
  sku_code: string
  product_name: string
  sku_status: string
  current_price: string
  cost_price: string
  promotion_price: string
  available_qty: number | null
  minimum_qty: number
  conflict_count: number
  conflict_promotion_nos: string[]
  timezone: string
  eligible: boolean
  below_cost: boolean
  block_reasons: string[]
  risk_warnings: string[]
}

export type AuditLogEntry = {
  id: number
  action: string
  actor_id: number
  actor_name: string
  before_json: Record<string, unknown> | null
  after_json: Record<string, unknown> | null
  metadata_json: Record<string, unknown> | null
  created_at: string
}

export type PromotionApprovalBrief = {
  id: number
  approval_no: string
  resource_version: number
  status: string
  requester_id: number
  requester_name: string
  approver_id: number | null
  approver_name: string | null
  decision_comment: string | null
  decided_at: string | null
  created_at: string
}

export type PromotionSummary = {
  id: number
  promotion_no: string
  name: string
  version: number
  status: PromotionStatus
  sku_code: string
  product_name: string
  original_price: string
  cost_price: string
  discount: string
  promotion_price: string
  below_cost: boolean
  starts_at: string
  ends_at: string
  duration_days: number
  minimum_qty: number
  timezone: string
  created_by: number
  creator_name: string
  latest_approval_id: number | null
  latest_approval_no: string | null
  latest_approval_status: string | null
  failure_reason: string | null
  conflict_promotion_no: string | null
  created_at: string
  updated_at: string
}

export type PromotionDetail = PromotionSummary & {
  item: {
    sku_id: number
    sku_code: string
    product_name: string
    original_price: string
    cost_price: string
    discount: string
    discount_rate: string
    promotion_price: string
    below_cost: boolean
  }
  approvals: PromotionApprovalBrief[]
  audit_logs: AuditLogEntry[]
}

export type PromotionSubmitResponse = {
  promotion_id: number
  promotion_no: string
  name: string
  version: number
  status: PromotionStatus
  approval_id: number
  approval_no: string
  approval_status: string
  sku_code: string
  original_price: string
  cost_price: string
  promotion_price: string
  below_cost: boolean
  risk_warnings: string[]
  starts_at: string
  ends_at: string
  timezone: string
  replayed: boolean
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | "cancelled"
export type ApprovalScope = "pending_for_me" | "processed_by_me" | "requested_by_me" | "all"

export type ApprovalSummary = {
  id: number
  approval_no: string
  action_type: string
  resource_type: string
  resource_id: number
  resource_no: string
  resource_name: string
  resource_version: number
  sku_code: string | null
  snapshot_amount: string | null
  status: ApprovalStatus
  requester_id: number
  requester_name: string
  approver_id: number | null
  approver_name: string | null
  decision_comment: string | null
  decided_at: string | null
  created_at: string
  can_decide: boolean
}

export type ApprovalDetail = ApprovalSummary & {
  shop_id: number
  shop_name: string
  payload_snapshot: Record<string, unknown>
  resource_status: string | null
  resource_failure_reason: string | null
  resource_conflict_promotion_no: string | null
  cannot_decide_reason: string | null
  audit_logs: AuditLogEntry[]
}

export type ApprovalDecisionResponse = {
  approval: ApprovalDetail
  execution_status: string | null
  execution_message: string
  job_id?: number | null
  job_no?: string | null
}

export type JobStatus = "pending" | "running" | "succeeded" | "retrying" | "failed" | "dead_lettered"
export type JobType =
  | "promotion_schedule"
  | "promotion_activate"
  | "promotion_complete"
  | "refund_execute"
  | "price_change_execute"
export type JobTab = "all" | "needs_attention" | "completed"

export type JobStateDiffItem = {
  label: string
  snapshot_value: string
  actual_value: string
}

export type JobSummary = {
  id: number
  job_no: string
  job_type: JobType
  status: JobStatus
  current_stage?: string
  resource_type: string
  resource_id: number
  resource_no: string
  resource_name: string
  resource_version: number
  attempts: number
  max_attempts: number
  available_at: string
  last_error: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}

export type JobDetail = JobSummary & {
  idempotency_key: string
  trace_id?: string | null
  payload: Record<string, unknown>
  result_json: Record<string, unknown> | null
  resource_status: string | null
  can_retry: boolean
  retry_hint: string | null
  audit_logs: AuditLogEntry[]
  tool_calls?: AgentToolCallTraceItem[]
  state_diff?: JobStateDiffItem[]
  manual_notes?: AuditLogEntry[]
}

export type JobRetryResponse = {
  job: JobDetail
  message: string
}

export type NotificationCategory = "approval" | "promotion" | "job" | "refund" | "price_change" | "inventory"

export type PriceChangeStatus =
  | "pending_approval"
  | "approved"
  | "processing"
  | "succeeded"
  | "rejected"
  | "cancelled"
  | "failed"

export type PriceHistoryItem = {
  id: number
  sku_id: number
  sku_code: string
  product_name: string
  old_price: string
  new_price: string
  changed_at: string
  actor_id: number | null
  actor_name: string | null
  approval_no: string | null
  price_change_request_id: number | null
  reason: string | null
}

export type PriceChangeSummary = {
  id: number
  request_no: string
  sku_id: number
  sku_code: string
  product_name: string
  old_price: string
  new_price: string
  cost_price: string
  reason: string
  status: PriceChangeStatus
  requester_id: number
  requester_name: string
  failure_reason: string | null
  executed_at: string | null
  approval_id: number | null
  approval_no: string | null
  approval_status: string | null
  created_at: string
  updated_at: string
}

export type PriceChangeDetail = PriceChangeSummary & {
  current_price: string
  sku_status: string
  job_id: number | null
  job_no: string | null
  job_status: string | null
  audit_logs: AuditLogEntry[]
}

export type PriceChangeSubmitResponse = {
  request_id: number
  request_no: string
  sku_code: string
  old_price: string
  new_price: string
  status: PriceChangeStatus
  approval_id: number
  approval_no: string
  approval_status: string
  replayed: boolean
  message: string
}

export type AnalyticsTrendPoint = {
  date_label: string
  full_date: string
  current_gmv: string
  previous_gmv: string
  current_orders: number
  previous_orders: number
}

export type AnalyticsSkuRankItem = {
  sku_code: string
  product_name: string
  units_sold: number
  paid_gmv: string
}

export type AnalyticsOverviewResponse = {
  shop_id: number
  shop_name: string
  timezone: string
  days: number
  start_date: string
  end_date: string
  prev_start_date: string
  prev_end_date: string
  paid_gmv: string
  prev_paid_gmv: string
  gmv_change_pct: string | null
  paid_orders: number
  prev_paid_orders: number
  avg_order_value: string
  prev_avg_order_value: string
  refunded_orders: number
  refund_rate: string
  prev_refund_rate: string
  trend: AnalyticsTrendPoint[]
  sku_ranking: AnalyticsSkuRankItem[]
  methodology: string
}

export type DailyReportResponse = {
  shop_id: number
  shop_name: string
  metrics: {
    report_date: string
    prev_date: string
    timezone: string
    paid_gmv: string
    prev_paid_gmv: string
    gmv_delta: string
    gmv_change_pct: string | null
    paid_orders: number
    avg_order_value: string
    refunded_orders: number
    refunded_amount: string
    refund_rate: string
  }
  headline: string
  facts: string[]
  analysis_boundary: string
  recommendations: string[]
  methodology: string
}

export type SkuTurnoverItem = {
  sku_code: string
  product_name: string
  category: string
  units_sold: number
  available_qty: number
  avg_daily_available_qty?: number
  reserved_qty: number
  turnover_rate: string
  low_stock: boolean
  low_stock_threshold: number
}

export type AnalyticsAnomalyItem = {
  kind: "low_stock" | "refund_rate"
  title: string
  detail: string
  badge: string
  severity: "warning" | "info"
}

export type InventoryTurnoverResponse = {
  shop_id: number
  shop_name: string
  timezone: string
  days: number
  start_date: string
  end_date: string
  total_units_sold: number
  total_available_qty: number
  total_avg_daily_available_qty?: number
  overall_turnover_rate: string
  low_stock_count: number
  low_stock_threshold: number
  items: SkuTurnoverItem[]
  anomalies: AnalyticsAnomalyItem[]
  methodology: string
}

export type PromotionReviewDayPoint = {
  day_label: string
  promo_date: string
  baseline_date: string
  promo_units: number
  baseline_units: number
  promo_gmv: string
  baseline_gmv: string
}

export type PromotionReviewResponse = {
  promotion_id: number
  promotion_no: string
  promotion_name: string
  status: string
  sku_codes: string[]
  timezone: string
  starts_at: string
  ends_at: string
  promo_start_date: string
  promo_end_date: string
  baseline_start_date: string
  baseline_end_date: string
  duration_days: number
  promo_units: number
  promo_gmv: string
  baseline_units: number
  baseline_gmv: string
  units_change_pct: string | null
  daily_comparison: PromotionReviewDayPoint[]
  methodology: string
  review_note: string
}

export type NotificationItem = {
  id: number
  category: NotificationCategory
  title: string
  content: string
  resource_type: string | null
  resource_id: number | null
  is_read: boolean
  read_at: string | null
  created_at: string
}

export type NotificationListResponse = {
  items: NotificationItem[]
  unread_count: number
}

export type ReadAllResponse = {
  updated_count: number
}

export type VisibilityScope = "org_all" | "org_operator" | "shop_operator" | "approver_only" | "admin_only"
export type KnowledgeStatus = "pending" | "indexing" | "indexed" | "failed"

export type KnowledgeChunkPreview = {
  chunk_id: number
  chunk_index: number
  section_title: string
  page_label: string
  content: string
  has_embedding: boolean
}

export type KnowledgeDocumentSummary = {
  id: number
  doc_no: string
  title: string
  version: number
  is_current: boolean
  shop_id: number | null
  visibility_scope: VisibilityScope
  visibility_label: string
  allowed_roles: string[]
  status: KnowledgeStatus
  embedding_model: string | null
  embedding_dim: number | null
  chunk_count: number
  last_error: string | null
  preview_section: string | null
  preview_page_label: string | null
  preview_excerpt: string | null
  indexed_at: string | null
  updated_at: string
}

export type KnowledgeDocumentDetail = KnowledgeDocumentSummary & {
  raw_content: string
  chunks: KnowledgeChunkPreview[]
}

export type KnowledgeCitationItem = {
  document_id: number
  doc_no: string
  title: string
  document_version: number
  chunk_id: number
  chunk_index: number
  section_title: string
  page_label: string
  visibility_scope: VisibilityScope
  visibility_label: string
  excerpt: string
  content: string
  vector_rank: number | null
  lexical_rank: number | null
  rrf_score: number
  rerank_score: number | null
}

export type KnowledgeSearchResponse = {
  query: string
  items: KnowledgeCitationItem[]
  vector_candidates: number
  lexical_candidates: number
  vector_degraded: boolean
  rerank_degraded: boolean
  embedding_model: string
  rerank_model: string | null
}

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        refetchOnWindowFocus: false,
        staleTime: 0,
      },
    },
  })
}

export function useCatalogQuery(auth: ShopReadProps) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "catalog"],
    queryFn: ({ signal }) => fetchShopJson<CatalogSku[]>("catalog", auth, { signal }),
  })
}

export function useCatalogSkuDetailQuery(auth: ShopReadProps, skuId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "catalog", "detail", skuId],
    queryFn: ({ signal }) => fetchShopJson<CatalogSkuDetail>(`catalog/${skuId}`, auth, { signal }),
    enabled,
  })
}

export function updateCatalogSkuRequest(
  auth: ShopReadProps,
  skuId: string | number,
  payload: CatalogSkuUpdateRequest,
) {
  return fetchShopJson<CatalogSkuDetail>(`catalog/${skuId}`, auth, { method: "PATCH", payload })
}

export function useWorkspaceSearchQuery(auth: ShopReadProps | null | undefined, keyword: string, enabled: boolean) {
  const q = keyword.trim()
  return useQuery({
    queryKey: ["shop", auth?.shopId ?? 0, "search", q],
    queryFn: ({ signal }) =>
      fetchShopJson<WorkspaceSearchResponse>(`search?q=${encodeURIComponent(q)}&limit=20`, auth!, { signal }),
    enabled: Boolean(auth && enabled && q.length > 0),
  })
}

export function useInventoryOverviewQuery(auth: ShopReadProps, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "inventory"],
    queryFn: ({ signal }) => fetchShopJson<InventoryOverviewResponse>("inventory", auth, { signal }),
    enabled,
  })
}

export function useInventoryMovementsQuery(
  auth: ShopReadProps,
  skuCode: string,
  movementType: string,
  enabled: boolean,
  days?: number,
) {
  const params = new URLSearchParams()
  if (skuCode) params.set("sku_code", skuCode)
  if (movementType) params.set("movement_type", movementType)
  if (days !== undefined) params.set("days", String(days))
  const suffix = params.toString() ? `inventory/movements?${params.toString()}` : "inventory/movements"
  return useQuery({
    queryKey: ["shop", auth.shopId, "inventory", "movements", skuCode, movementType, days ?? "all"],
    queryFn: ({ signal }) => fetchShopJson<InventoryMovementItem[]>(suffix, auth, { signal }),
    enabled,
  })
}

export function applyInventoryMovementRequest(
  auth: ShopReadProps,
  skuCode: string,
  payload: {
    movement_type: InventoryMutationType
    quantity: number
    reference_id: string
    expected_version?: number
    note?: string
  },
  idempotencyKey?: string,
) {
  return fetchShopJson<InventoryMovementMutationResponse>(
    `inventory/${encodeURIComponent(skuCode)}/movements`,
    auth,
    { payload, idempotencyKey },
  )
}

export function useOrdersQuery(auth: ShopReadProps) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "orders"],
    queryFn: ({ signal }) => fetchShopJson<OrderSummary[]>("orders", auth, { signal }),
  })
}

export function useOrderDetailQuery(auth: ShopReadProps, orderId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "orders", orderId],
    queryFn: ({ signal }) => fetchShopJson<OrderDetail>(`orders/${orderId}`, auth, { signal }),
    enabled,
  })
}

export function useRefundsQuery(auth: ShopReadProps, enabled: boolean, status = "") {
  const path = status ? `refunds?status=${encodeURIComponent(status)}` : "refunds"
  return useQuery({
    queryKey: ["shop", auth.shopId, "refunds", status],
    queryFn: ({ signal }) => fetchShopJson<RefundSummary[]>(path, auth, { signal }),
    enabled,
  })
}

export function useRefundDetailQuery(auth: ShopReadProps, refundId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "refunds", "detail", refundId],
    queryFn: ({ signal }) => fetchShopJson<RefundDetail>(`refunds/${refundId}`, auth, { signal }),
    enabled,
  })
}

export function submitRefundRequest(
  auth: ShopReadProps,
  payload: { order_id: number; amount: string; reason: string },
  idempotencyKey?: string,
) {
  return fetchShopJson<RefundSubmitResponse>("refunds", auth, { payload, idempotencyKey })
}

export function cancelRefundRequest(auth: ShopReadProps, refundId: number) {
  return fetchShopJson<RefundDetail>(`refunds/${refundId}/cancel`, auth, { payload: {} })
}

export function usePromotionsQuery(auth: ShopReadProps) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "promotions"],
    queryFn: ({ signal }) => fetchShopJson<PromotionSummary[]>("promotions", auth, { signal }),
  })
}

export function usePromotionDetailQuery(auth: ShopReadProps, promotionId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "promotions", promotionId],
    queryFn: ({ signal }) => fetchShopJson<PromotionDetail>(`promotions/${promotionId}`, auth, { signal }),
    enabled,
  })
}

export function useApprovalsQuery(auth: ShopReadProps, scope: ApprovalScope) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "approvals", scope],
    queryFn: ({ signal }) => fetchShopJson<ApprovalSummary[]>(`approvals?scope=${scope}`, auth, { signal }),
  })
}

export function useApprovalDetailQuery(auth: ShopReadProps, approvalId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "approvals", "detail", approvalId],
    queryFn: ({ signal }) => fetchShopJson<ApprovalDetail>(`approvals/${approvalId}`, auth, { signal }),
    enabled,
  })
}

export function submitPromotionRequest(
  auth: ShopReadProps,
  payload: { name?: string; sku_code: string; discount: string; start_date: string; duration_days: number },
  idempotencyKey?: string,
) {
  return fetchShopJson<PromotionSubmitResponse>("promotions", auth, { payload, idempotencyKey })
}

export function previewPromotionCheckRequest(auth: ShopReadProps, payload: PromotionPreviewCheckRequest) {
  return fetchShopJson<PromotionPreviewCheckResponse>("promotions/preview-check", auth, { payload })
}

export function savePromotionDraftRequest(
  auth: ShopReadProps,
  payload: { name?: string; sku_code: string; discount: string; start_date: string; duration_days: number },
) {
  return fetchShopJson<PromotionDetail>("promotions/draft", auth, { payload })
}

export function submitPromotionDraftRequest(
  auth: ShopReadProps,
  promotionId: number,
  payload?: { name?: string; sku_code: string; discount: string; start_date: string; duration_days: number },
  idempotencyKey?: string,
) {
  return fetchShopJson<PromotionSubmitResponse>(`promotions/${promotionId}/submit`, auth, {
    payload: payload ?? {},
    idempotencyKey,
  })
}

export function cancelPromotionRequest(auth: ShopReadProps, promotionId: number) {
  return fetchShopJson<PromotionDetail>(`promotions/${promotionId}/cancel`, auth, { payload: {} })
}

export function revisePromotionRequest(
  auth: ShopReadProps,
  promotionId: number,
  payload: { name?: string; discount: string; start_date: string; duration_days: number; reason?: string },
  idempotencyKey?: string,
) {
  return fetchShopJson<PromotionSubmitResponse>(`promotions/${promotionId}/revise`, auth, {
    payload,
    idempotencyKey,
  })
}

export function approveApprovalRequest(auth: ShopReadProps, approvalId: number, comment?: string) {
  return fetchShopJson<ApprovalDecisionResponse>(`approvals/${approvalId}/approve`, auth, {
    payload: comment ? { comment } : {},
  })
}

export function rejectApprovalRequest(auth: ShopReadProps, approvalId: number, comment: string) {
  return fetchShopJson<ApprovalDecisionResponse>(`approvals/${approvalId}/reject`, auth, {
    payload: { comment },
  })
}

export function useJobsQuery(auth: ShopReadProps, tab: JobTab) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "jobs", tab],
    queryFn: ({ signal }) => fetchShopJson<JobSummary[]>(`jobs?tab=${tab}`, auth, { signal }),
  })
}

export function useJobDetailQuery(auth: ShopReadProps, jobId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "jobs", "detail", jobId],
    queryFn: ({ signal }) => fetchShopJson<JobDetail>(`jobs/${jobId}`, auth, { signal }),
    enabled,
  })
}

export function retryJobRequest(auth: ShopReadProps, jobId: number) {
  return fetchShopJson<JobRetryResponse>(`jobs/${jobId}/retry`, auth, { payload: {} })
}

export function addJobManualNoteRequest(auth: ShopReadProps, jobId: number, note: string) {
  return fetchShopJson<JobDetail>(`jobs/${jobId}/notes`, auth, { payload: { note } })
}

export function useNotificationsQuery(auth: ShopReadProps, unreadOnly: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "notifications", unreadOnly],
    queryFn: ({ signal }) =>
      fetchShopJson<NotificationListResponse>(`notifications?unread_only=${unreadOnly}`, auth, { signal }),
  })
}

export function markNotificationReadRequest(auth: ShopReadProps, notificationId: number) {
  return fetchShopJson<NotificationItem>(`notifications/${notificationId}/read`, auth, { payload: {} })
}

export function markAllNotificationsReadRequest(auth: ShopReadProps) {
  return fetchShopJson<ReadAllResponse>("notifications/read-all", auth, { payload: {} })
}

export function usePriceHistoriesQuery(auth: ShopReadProps, skuCode: string, enabled: boolean) {
  const path = skuCode ? `price-changes/histories?sku_code=${encodeURIComponent(skuCode)}` : "price-changes/histories"
  return useQuery({
    queryKey: ["shop", auth.shopId, "price-changes", "histories", skuCode],
    queryFn: ({ signal }) => fetchShopJson<PriceHistoryItem[]>(path, auth, { signal }),
    enabled,
  })
}

export function usePriceChangesQuery(auth: ShopReadProps, skuCode: string, enabled: boolean) {
  const path = skuCode ? `price-changes?sku_code=${encodeURIComponent(skuCode)}` : "price-changes"
  return useQuery({
    queryKey: ["shop", auth.shopId, "price-changes", "list", skuCode],
    queryFn: ({ signal }) => fetchShopJson<PriceChangeSummary[]>(path, auth, { signal }),
    enabled,
  })
}

export function usePriceChangeDetailQuery(auth: ShopReadProps, requestId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "price-changes", "detail", requestId],
    queryFn: ({ signal }) => fetchShopJson<PriceChangeDetail>(`price-changes/${requestId}`, auth, { signal }),
    enabled,
  })
}

export function submitPriceChangeRequest(
  auth: ShopReadProps,
  payload: { sku_code: string; new_price: string; reason: string },
  idempotencyKey?: string,
) {
  return fetchShopJson<PriceChangeSubmitResponse>("price-changes", auth, { payload, idempotencyKey })
}

export function cancelPriceChangeRequest(auth: ShopReadProps, requestId: number) {
  return fetchShopJson<PriceChangeDetail>(`price-changes/${requestId}/cancel`, auth, { payload: {} })
}

export function useAnalyticsOverviewQuery(auth: ShopReadProps, days: number, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "analytics", "overview", days],
    queryFn: ({ signal }) => fetchShopJson<AnalyticsOverviewResponse>(`analytics/overview?days=${days}`, auth, { signal }),
    enabled,
  })
}

export function useDailyReportQuery(auth: ShopReadProps, enabled: boolean, reportDate = "") {
  const path = reportDate
    ? `analytics/daily-report?report_date=${encodeURIComponent(reportDate)}`
    : "analytics/daily-report"
  return useQuery({
    queryKey: ["shop", auth.shopId, "analytics", "daily-report", reportDate],
    queryFn: ({ signal }) => fetchShopJson<DailyReportResponse>(path, auth, { signal }),
    enabled,
  })
}

export function useInventoryTurnoverQuery(auth: ShopReadProps, days: number, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "analytics", "inventory-turnover", days],
    queryFn: ({ signal }) =>
      fetchShopJson<InventoryTurnoverResponse>(`analytics/inventory-turnover?days=${days}`, auth, { signal }),
    enabled,
  })
}

export function usePromotionReviewQuery(auth: ShopReadProps, promotionId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "promotions", "review", promotionId],
    queryFn: ({ signal }) => fetchShopJson<PromotionReviewResponse>(`promotions/${promotionId}/review`, auth, { signal }),
    enabled: Boolean(enabled && promotionId),
  })
}

export function useKnowledgeDocumentsQuery(auth: ShopReadProps, keyword = "", status = "all") {
  const params = new URLSearchParams()
  if (keyword.trim()) params.set("keyword", keyword.trim())
  if (status && status !== "all") params.set("status", status)
  const path = params.toString() ? `knowledge/documents?${params.toString()}` : "knowledge/documents"
  return useQuery({
    queryKey: ["shop", auth.shopId, "knowledge", "documents", keyword, status],
    queryFn: ({ signal }) => fetchShopJson<KnowledgeDocumentSummary[]>(path, auth, { signal }),
  })
}

export function useKnowledgeDocumentDetailQuery(
  auth: ShopReadProps,
  documentId: number | null,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "knowledge", "detail", documentId],
    queryFn: ({ signal }) =>
      fetchShopJson<KnowledgeDocumentDetail>(`knowledge/documents/${documentId}`, auth, { signal }),
    enabled: Boolean(enabled && documentId),
  })
}

export function createKnowledgeDocumentRequest(
  auth: ShopReadProps,
  payload: {
    doc_no?: string
    title: string
    visibility_scope: VisibilityScope
    shop_only?: boolean
    raw_content: string
  },
) {
  return fetchShopJson<KnowledgeDocumentDetail>("knowledge/documents", auth, { payload })
}

export function reindexKnowledgeDocumentRequest(auth: ShopReadProps, documentId: number) {
  return fetchShopJson<KnowledgeDocumentDetail>(`knowledge/documents/${documentId}/reindex`, auth, {
    payload: {},
  })
}

export function searchKnowledgeRequest(
  auth: ShopReadProps,
  payload: { query: string; top_n?: number },
) {
  return fetchShopJson<KnowledgeSearchResponse>("knowledge/search", auth, { payload })
}

export type AuditRecordItem = {
  id: number
  action: string
  resource_type: string
  resource_id: number
  actor_id: number
  actor_name: string
  shop_id: number
  shop_name: string
  trace_id?: string | null
  before_json?: Record<string, unknown> | null
  after_json?: Record<string, unknown> | null
  metadata_json?: Record<string, unknown> | null
  created_at: string
}

export type AuditListResponse = {
  items: AuditRecordItem[]
  total: number
}

export type AgentToolCallTraceItem = {
  id: number
  tool_name: string
  status: string
  duration_ms?: number | null
  error?: string | null
  response_summary?: Record<string, unknown> | null
  created_at: string
}

export type AgentTaskTraceItem = {
  task_id: number
  session_id: number
  task_no: string
  task_type: string
  status: string
  actor_id: number
  actor_name: string
  llm_provider?: string | null
  model_name?: string | null
  trace_id?: string | null
  user_message: string
  total_duration_ms: number
  tool_calls: AgentToolCallTraceItem[]
  created_at: string
}

export type AgentTraceListResponse = {
  items: AgentTaskTraceItem[]
  total: number
}

export type FlatCallRecordItem = {
  call_id: string
  task_id: number
  task_no: string
  call_type: "model" | "tool"
  purpose: string
  target: string
  status: string
  duration_ms: number
  error?: string | null
  summary: string
  trace_id?: string | null
  created_at: string
}

export type FlatCallListResponse = {
  items: FlatCallRecordItem[]
  total: number
}

export type FlatCallImpactStep = {
  title: string
  detail: string
  status: "done" | "failed" | "blocked"
}

export type FlatCallDetailResponse = FlatCallRecordItem & {
  shop_name: string
  actor_name: string
  task_type: string
  task_status: string
  user_message: string
  llm_provider?: string | null
  model_name?: string | null
  impact_steps: FlatCallImpactStep[]
  advice: string
}

export function useShopFlatCallsQuery(
  auth: ShopReadProps,
  filters: { callType?: string; status?: string; traceId?: string; keyword?: string },
  enabled = true,
) {
  const params = new URLSearchParams()
  if (filters.callType && filters.callType !== "all") params.set("call_type", filters.callType)
  if (filters.status && filters.status !== "all") params.set("status", filters.status)
  if (filters.traceId?.trim()) params.set("trace_id", filters.traceId.trim())
  if (filters.keyword?.trim()) params.set("keyword", filters.keyword.trim())
  const path = params.toString() ? `agent/calls?${params.toString()}` : "agent/calls"
  return useQuery({
    queryKey: ["shop", auth.shopId, "agent", "calls", filters],
    queryFn: ({ signal }) => fetchShopJson<FlatCallListResponse>(path, auth, { signal }),
    enabled,
  })
}

export function useShopFlatCallDetailQuery(auth: ShopReadProps, callId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "agent", "calls", "detail", callId],
    queryFn: ({ signal }) => fetchShopJson<FlatCallDetailResponse>(`agent/calls/${encodeURIComponent(callId)}`, auth, { signal }),
    enabled,
  })
}

export function useShopAuditLogs(
  auth: ShopReadProps,
  filters: { action?: string; keyword?: string; traceId?: string; businessDate?: string },
  enabled = true,
) {
  const params = new URLSearchParams()
  if (filters.action?.trim()) params.set("action", filters.action.trim())
  if (filters.keyword?.trim()) params.set("keyword", filters.keyword.trim())
  if (filters.traceId?.trim()) params.set("trace_id", filters.traceId.trim())
  if (filters.businessDate?.trim()) params.set("business_date", filters.businessDate.trim())
  const path = params.toString() ? `audit-logs?${params.toString()}` : "audit-logs"
  return useQuery({
    queryKey: ["shop", auth.shopId, "audit-logs", filters],
    queryFn: ({ signal }) => fetchShopJson<AuditListResponse>(path, auth, { signal }),
    enabled,
  })
}

export function useShopAgentTraces(
  auth: ShopReadProps,
  filters: { taskType?: string; status?: string; traceId?: string; keyword?: string },
  enabled = true,
) {
  const params = new URLSearchParams()
  if (filters.taskType?.trim()) params.set("task_type", filters.taskType.trim())
  if (filters.status?.trim()) params.set("status", filters.status.trim())
  if (filters.traceId?.trim()) params.set("trace_id", filters.traceId.trim())
  if (filters.keyword?.trim()) params.set("keyword", filters.keyword.trim())
  const path = params.toString() ? `agent/traces?${params.toString()}` : "agent/traces"
  return useQuery({
    queryKey: ["shop", auth.shopId, "agent", "traces", filters],
    queryFn: ({ signal }) => fetchShopJson<AgentTraceListResponse>(path, auth, { signal }),
    enabled,
  })
}

export type OrgRole = "admin" | "operator" | "approver"

export type MemberScopeItem = {
  shop_id?: number | null
  shop_name: string
  role: OrgRole
}

export type OrgMemberItem = {
  user_id: number
  username: string
  name: string
  status: string
  primary_role: OrgRole
  role_label: string
  scope_type: "org" | "shops"
  scope_summary: string
  shop_ids: number[]
  scopes: MemberScopeItem[]
  capabilities: string[]
  data_boundary: string
  forbidden_actions: string[]
  last_audit_id?: number | null
  last_change_before?: string | null
  last_change_after?: string | null
}

export type OrgMemberListResponse = {
  organization_id: number
  organization_name: string
  items: OrgMemberItem[]
}

export type OrgShopOverviewItem = {
  id: number
  shop_code?: string
  name: string
  platform: string
  timezone: string
  status: string
  member_count: number
  sku_count: number
}

export type OrgShopListResponse = {
  organization_id: number
  organization_code?: string
  organization_name: string
  organization_status?: string
  items: OrgShopOverviewItem[]
}

export function useOrgMembers(
  auth: ApiAuthProps,
  filters: { keyword?: string; role?: string; shopId?: number },
  enabled: boolean,
) {
  const params = new URLSearchParams()
  if (filters.keyword?.trim()) params.set("keyword", filters.keyword.trim())
  if (filters.role && filters.role !== "all") params.set("role", filters.role)
  if (filters.shopId) params.set("shop_id", String(filters.shopId))
  const path = params.toString() ? `org/members?${params.toString()}` : "org/members"
  return useQuery({
    queryKey: ["org", "members", filters],
    queryFn: ({ signal }) => fetchApiJson<OrgMemberListResponse>(path, auth, { signal }),
    enabled,
  })
}

export function useOrgShops(auth: ApiAuthProps, enabled: boolean) {
  return useQuery({
    queryKey: ["org", "shops"],
    queryFn: ({ signal }) => fetchApiJson<OrgShopListResponse>("org/shops", auth, { signal }),
    enabled,
  })
}

export function createOrgMemberRequest(
  auth: ApiAuthProps,
  payload: {
    username: string
    name: string
    password: string
    role: OrgRole
    scope_type: "org" | "shops"
    shop_ids: number[]
  },
) {
  return fetchApiJson<OrgMemberItem>("org/members", auth, { method: "POST", payload })
}

export function updateOrgMemberRequest(
  auth: ApiAuthProps,
  userId: number,
  payload: {
    name?: string
    status?: "active" | "disabled"
    role?: OrgRole
    scope_type?: "org" | "shops"
    shop_ids?: number[]
  },
) {
  return fetchApiJson<OrgMemberItem>(`org/members/${userId}`, auth, { method: "PATCH", payload })
}

export type FaultScenario =
  | "worker_transient_error"
  | "worker_non_retryable_error"
  | "rerank_timeout"

export type SandboxFaultRuleItem = {
  id: number
  shop_id?: number | null
  scenario: FaultScenario
  target_job_no?: string | null
  target_resource_type?: string | null
  remaining_hits: number
  enabled: boolean
  created_at: string
  updated_at: string
}

export type SandboxOperationLogItem = {
  id: number
  action: string
  actor_name: string
  summary: string
  trace_id?: string | null
  created_at: string
}

export type SandboxStatusResponse = {
  sandbox_mode: boolean
  environment_label: string
  business_date: string
  default_business_date: string
  timezone: string
  stats: {
    shops: number
    skus: number
    orders: number
    promotions: number
    approvals: number
    jobs: number
    knowledge_docs: number
  }
  fault_rules: SandboxFaultRuleItem[]
  recent_operations: SandboxOperationLogItem[]
}

export type SandboxSeedResponse = {
  status: SandboxStatusResponse
  seeded: Record<string, unknown>
  message: string
}

export function useSandboxStatus(auth: ApiAuthProps, enabled: boolean) {
  return useQuery({
    queryKey: ["sandbox", "status"],
    queryFn: ({ signal }) => fetchApiJson<SandboxStatusResponse>("sandbox/status", auth, { signal }),
    enabled,
  })
}

export function triggerSandboxSeedRequest(auth: ApiAuthProps) {
  return fetchApiJson<SandboxSeedResponse>("sandbox/seed", auth, { method: "POST", payload: {} })
}

export function updateSandboxClockRequest(
  auth: ApiAuthProps,
  payload: { action: "set" | "advance" | "reset"; business_date?: string; advance_days?: number },
) {
  return fetchApiJson<SandboxStatusResponse>("sandbox/clock", auth, { method: "POST", payload })
}

export function createSandboxFaultRequest(
  auth: ApiAuthProps,
  payload: {
    scenario: FaultScenario
    shop_id?: number
    target_job_no?: string
    target_resource_type?: string
    remaining_hits: number
  },
) {
  return fetchApiJson<SandboxFaultRuleItem>("sandbox/faults", auth, { method: "POST", payload })
}

export function disableSandboxFaultRequest(auth: ApiAuthProps, ruleId: number) {
  return fetchApiJson<SandboxFaultRuleItem>(`sandbox/faults/${ruleId}`, auth, { method: "DELETE" })
}

export type ConversationMemorySummary = {
  summary_text: string
  summarized_message_count: number
  window_size: number
  key_entities: string[]
  estimated_tokens_saved: number
  updated_at: string
}

export type AgentSessionSummary = {
  id: number
  shop_id: number
  title: string
  message_count: number
  last_kind: string | null
  has_pending_plan: boolean
  awaiting_follow_up: "promotion" | "refund" | "price_change" | null
  interrupted_workflows?: number
  memory_summary?: ConversationMemorySummary | null
  created_at: string
  updated_at: string
}

export type AgentSessionMessageItem = {
  id: number
  role: "user" | "assistant"
  content: string
  created_at: string
  answer: Record<string, unknown> | null
}

export type AgentSessionDetail = {
  id: number
  shop_id: number
  title: string
  has_pending_plan: boolean
  awaiting_follow_up: "promotion" | "refund" | "price_change" | null
  interrupted_workflows?: number
  memory_summary?: ConversationMemorySummary | null
  created_at: string
  updated_at: string
  messages: AgentSessionMessageItem[]
}

export type AgentSessionDeleteResponse = {
  deleted: boolean
  session_id: number
}

export type ApprovalResolutionSummary = {
  approval_id: number
  approval_no: string
  resource_type: string
  resource_no: string
  decision: "approved" | "rejected"
  approver_name: string
  decision_comment?: string | null
  execution_status?: string | null
  execution_message: string
  job_no?: string | null
  thread_id: string
  resumed_at: string
}

export type CheckpointStepItem = {
  checkpoint_id: string
  parent_checkpoint_id?: string | null
  step?: number | null
  source?: string | null
  next_nodes: string[]
  writes_keys: string[]
  interrupted: boolean
  state_preview: Record<string, unknown>
  created_at: string
}

export type ApprovalWorkflowTrace = {
  approval_id: number
  approval_no: string
  resource_type: string
  thread_id: string
  status: "interrupted" | "resumed_approved" | "resumed_rejected" | "cancelled"
  interrupt_payload?: Record<string, unknown> | null
  resume_payload?: Record<string, unknown> | null
  resumed_message_id?: number | null
  created_at: string
  resumed_at?: string | null
  history: CheckpointStepItem[]
}

export type AgentSessionCheckpointsResponse = {
  session_id: number
  shop_id: number
  main_thread_id: string
  main_history: CheckpointStepItem[]
  approval_workflows: ApprovalWorkflowTrace[]
}

export function fetchAgentSessions(auth: ShopReadProps, limit = 30, signal?: AbortSignal) {
  return fetchShopJson<AgentSessionSummary[]>(`agent/sessions?limit=${limit}`, auth, { signal })
}

export function fetchAgentSessionDetail(auth: ShopReadProps, sessionId: number, signal?: AbortSignal) {
  return fetchShopJson<AgentSessionDetail>(`agent/sessions/${sessionId}`, auth, { signal })
}

export function fetchAgentSessionCheckpoints(
  auth: ShopReadProps,
  sessionId: number,
  limit = 30,
  signal?: AbortSignal,
) {
  return fetchShopJson<AgentSessionCheckpointsResponse>(
    `agent/sessions/${sessionId}/checkpoints?limit=${limit}`,
    auth,
    { signal },
  )
}

export function renameAgentSessionRequest(auth: ShopReadProps, sessionId: number, title: string) {
  return fetchShopJson<AgentSessionSummary>(`agent/sessions/${sessionId}`, auth, {
    method: "PATCH",
    payload: { title },
  })
}

export function deleteAgentSessionRequest(auth: ShopReadProps, sessionId: number) {
  return fetchShopJson<AgentSessionDeleteResponse>(`agent/sessions/${sessionId}`, auth, {
    method: "DELETE",
  })
}

export type ResearchActionHint = {
  action_type: "promotion" | "price_change" | "restock_view"
  sku_code: string
  product_name?: string | null
  label: string
  prompt?: string | null
  target_route?: string | null
}

export type CatalogHealthIssue = {
  sku_code: string
  product_name: string
  category: string
  status: string
  issue_code:
    | "negative_margin"
    | "low_margin"
    | "invalid_price_or_cost"
    | "missing_inventory"
    | "inactive_with_reserved"
    | "missing_metadata"
  severity: "error" | "warning"
  title: string
  detail: string
  suggestion: string
  suggested_action: "price_change" | "inventory" | "none"
}

export type ReplenishmentSuggestionItem = {
  sku_code: string
  product_name: string
  category: string
  current_price: string
  cost_price: string
  available_qty: number | null
  reserved_qty: number | null
  units_sold: number
  daily_sales: string
  days_of_supply: string | null
  safety_days: number
  recommended_restock_qty: number
  priority: "urgent" | "recommended" | "healthy"
  reason: string
}

export type CatalogHealthResponse = {
  shop_id: number
  shop_name: string
  timezone: string
  days: number
  safety_days: number
  low_stock_threshold: number
  start_date: string
  end_date: string
  total_skus: number
  active_skus: number
  issue_count: number
  error_issue_count: number
  urgent_restock_count: number
  recommended_restock_count: number
  total_recommended_qty: number
  issues: CatalogHealthIssue[]
  replenishment_items: ReplenishmentSuggestionItem[]
  methodology: string
}

export function useCatalogHealthQuery(
  auth: ShopReadProps,
  days: number,
  safetyDays: number,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["shop", auth.shopId, "catalog", "health", days, safetyDays],
    queryFn: ({ signal }) =>
      fetchShopJson<CatalogHealthResponse>(
        `catalog/health?days=${days}&safety_days=${safetyDays}`,
        auth,
        { signal },
      ),
    enabled,
  })
}
