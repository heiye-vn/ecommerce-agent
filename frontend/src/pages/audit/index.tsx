import { SearchOutlined } from "@ant-design/icons"
import { Alert, Button, Input, Select, Spin, Table, Tabs } from "antd"
import type { ColumnsType } from "antd/es/table"
import { useState } from "react"
import { Link, useParams, useSearchParams } from "react-router-dom"

import { ApiError } from "../../api/client"
import {
  useShopAgentTraces,
  useShopAuditLogs,
  useShopFlatCallDetailQuery,
  useShopFlatCallsQuery,
  type AgentTaskTraceItem,
  type AuditRecordItem,
  type FlatCallRecordItem,
} from "../../api/queries"
import type { ShopReadProps } from "../../auth"
import styles from "./index.module.css"

function formatTime(iso: string) {
  return iso.slice(0, 19).replace("T", " ")
}

function formatJsonBlock(data?: Record<string, unknown> | null) {
  if (!data || Object.keys(data).length === 0) return "无"
  return JSON.stringify(data, null, 2)
}

function resolveResourcePath(resourceType: string, resourceId: string | number): string | null {
  const normalizedId = String(resourceId ?? "").trim()
  if (!normalizedId) return null
  switch (resourceType) {
    case "promotion":
      return `/promotions/${normalizedId}`
    case "approval":
      return `/approvals/${normalizedId}`
    case "refund":
      return `/orders/refunds/${normalizedId}`
    case "price_change":
      return `/catalog/price-changes/${normalizedId}`
    case "sku":
      return `/catalog/${normalizedId}`
    case "job":
      return `/tasks/${normalizedId}`
    default:
      return null
  }
}

function formatImpactStatus(status: "done" | "failed" | "blocked") {
  if (status === "failed") return { label: "失败", className: styles.pillError }
  if (status === "blocked") return { label: "阻塞", className: styles.pillNeutral }
  return { label: "已完成", className: styles.pillSuccess }
}

function CallDetailView({
  callId,
  shopName,
  ...auth
}: ShopReadProps & { shopName: string; callId: string }) {
  const detailQuery = useShopFlatCallDetailQuery(auth, callId, Boolean(callId))
  const detail = detailQuery.data
  const isFailure = Boolean(
    detail &&
      (detail.error ||
        detail.status === "failed" ||
        detail.status === "unsupported" ||
        detail.status.endsWith("_blocked")),
  )

  return (
    <main className={styles.page}>
      <nav className={styles.breadcrumb} aria-label="面包屑">
        <span>运营工作台</span>
        <span aria-hidden="true">/</span>
        <Link to="/audit" className={styles.inlineLink}>
          审计与调用记录
        </Link>
        <span aria-hidden="true">/</span>
        <Link to="/audit?tab=traces" className={styles.inlineLink}>
          工具与模型调用
        </Link>
        <span aria-hidden="true">/</span>
        <strong aria-current="page">{detail?.call_id ?? callId}</strong>
      </nav>

      <div className={styles.headerBar}>
        <div>
          <h1>{isFailure ? "工具与模型调用失败" : "调用详情"}</h1>
          <p className={styles.summary}>
            追溯「{shopName}」单次模型或工具执行输入、耗时与对所属任务的影响链路。
          </p>
        </div>
        <div className={styles.traceFilterPill}>
          {detail?.task_id ? (
            <Link to={`/tasks/${detail.task_id}`} className={styles.linkBtn}>
              查看关联任务
            </Link>
          ) : null}
          <Link to="/audit?tab=traces" className={styles.linkBtn}>
            返回调用记录
          </Link>
        </div>
      </div>

      {detailQuery.error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={
            detailQuery.error instanceof ApiError
              ? detailQuery.error.message
              : "加载调用详情失败"
          }
        />
      )}

      {detailQuery.isLoading ? (
        <div className={styles.panel} style={{ padding: 32, textAlign: "center" }}>
          <Spin />
        </div>
      ) : detail ? (
        <>
          <Alert
            type={isFailure ? "error" : "success"}
            showIcon
            style={{ marginBottom: 16 }}
            message={
              isFailure
                ? `${detail.target} 执行异常（${detail.status}）`
                : `${detail.target} 调用已完成`
            }
            description={detail.error ?? detail.summary}
          />

          <div className={styles.layoutGrid}>
            <section className={styles.panel}>
              <div className={styles.sideHeader}>
                <h2>本次调用明细</h2>
                <span
                  className={`${styles.statusPill} ${
                    isFailure ? styles.pillError : styles.pillSuccess
                  }`}
                >
                  {detail.status}
                </span>
              </div>
              <div className={styles.detailBody}>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>调用编号 / 类型</span>
                  <span className={styles.metaValue}>
                    <span className={styles.monoText}>{detail.call_id}</span> ·{" "}
                    {detail.call_type === "model" ? "模型调用" : "工具调用"}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>调用目标 / 用途</span>
                  <span className={styles.metaValue}>
                    <span className={styles.monoText}>{detail.target}</span> · {detail.purpose}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>耗时 / 发生时间</span>
                  <span className={`${styles.metaValue} ${styles.monoText}`}>
                    {detail.duration_ms} ms · {formatTime(detail.created_at)}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>模型渠道与模型（后端 .env 托管）</span>
                  <span className={`${styles.metaValue} ${styles.monoText}`}>
                    {detail.llm_provider ?? "—"} / {detail.model_name ?? "—"}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>所属店铺 / 发起人</span>
                  <span className={styles.metaValue}>
                    {detail.shop_name} · {detail.actor_name}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>关联任务</span>
                  <span className={styles.metaValue}>
                    <span className={styles.monoText}>{detail.task_no}</span> · {detail.task_type}（
                    {detail.task_status}）
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>Trace ID</span>
                  <span className={`${styles.metaValue} ${styles.monoText}`}>
                    {detail.trace_id ?? "未绑定"}
                  </span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>提问摘要</span>
                  <span className={styles.metaValue}>{detail.user_message || "—"}</span>
                </div>
                <div className={styles.metaRow}>
                  <span className={styles.metaLabel}>输出摘要</span>
                  <span className={styles.metaValue}>{detail.summary || "—"}</span>
                </div>
              </div>
            </section>

            <div className={styles.sideStack}>
              <aside className={styles.sideCard} aria-label="任务影响步骤">
                <div className={styles.sideHeader}>
                  <h2>任务影响步骤</h2>
                  <span className={`${styles.statusPill} ${styles.pillNeutral}`}>
                    {detail.impact_steps.length} 步
                  </span>
                </div>
                <div className={styles.detailBody}>
                  {detail.impact_steps.length === 0 ? (
                    <span className={styles.metaValue}>暂无步骤影响记录。</span>
                  ) : (
                    <ul className={styles.impactList}>
                      {detail.impact_steps.map((step, index) => {
                        const badge = formatImpactStatus(step.status)
                        return (
                          <li key={`${step.title}-${index}`} className={styles.impactItem}>
                            <div className={styles.impactTop}>
                              <span>{step.title}</span>
                              <span className={`${styles.statusPill} ${badge.className}`}>
                                {badge.label}
                              </span>
                            </div>
                            <div className={styles.impactDetail}>{step.detail}</div>
                          </li>
                        )
                      })}
                    </ul>
                  )}
                </div>
              </aside>

              <section className={styles.sideCard}>
                <div className={styles.sideHeader}>
                  <h2>处理建议</h2>
                </div>
                <div className={styles.detailBody}>
                  <div className={styles.noticeBox}>{detail.advice}</div>
                  {detail.trace_id && (
                    <div>
                      <Link
                        to={`/audit?tab=traces&trace=${encodeURIComponent(detail.trace_id)}`}
                        className={styles.inlineLink}
                      >
                        按此 Trace 检索关联调用
                      </Link>
                    </div>
                  )}
                </div>
              </section>
            </div>
          </div>
        </>
      ) : null}
    </main>
  )
}

function AuditListView({ shopName, ...auth }: ShopReadProps & { shopName: string }) {
  const [searchParams] = useSearchParams()
  const [activeTab, setActiveTab] = useState(() =>
    searchParams.get("tab") === "traces" ? "traces" : "audit",
  )
  const [traceFilter, setTraceFilter] = useState(() => searchParams.get("trace") ?? "")
  const [businessDate, setBusinessDate] = useState("")
  const [auditKeyword, setAuditKeyword] = useState("")
  const [auditActionFilter, setAuditActionFilter] = useState("all")
  const [selectedAuditId, setSelectedAuditId] = useState<number | null>(null)

  const [traceKeyword, setTraceKeyword] = useState("")
  const [taskTypeFilter, setTaskTypeFilter] = useState("all")
  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(null)
  const [traceViewMode, setTraceViewMode] = useState<"traces" | "flat">("traces")
  const [flatCallType, setFlatCallType] = useState("all")
  const [flatStatus, setFlatStatus] = useState("all")
  const [selectedFlatCallId, setSelectedFlatCallId] = useState<string | null>(null)

  const auditQuery = useShopAuditLogs(auth, {
    action: auditActionFilter === "all" ? undefined : auditActionFilter,
    keyword: auditKeyword,
    traceId: traceFilter,
    businessDate,
  })
  const traceQuery = useShopAgentTraces(auth, {
    taskType: taskTypeFilter === "all" ? undefined : taskTypeFilter,
    keyword: traceKeyword,
    traceId: traceFilter,
  })
  const flatCallsQuery = useShopFlatCallsQuery(
    auth,
    {
      callType: flatCallType,
      status: flatStatus,
      traceId: traceFilter,
      keyword: traceKeyword,
    },
    activeTab === "traces" && traceViewMode === "flat",
  )

  const auditItems = auditQuery.data?.items ?? []
  const selectedAudit =
    auditItems.find(item => item.id === selectedAuditId) ?? auditItems[0] ?? null

  const traceItems = traceQuery.data?.items ?? []
  const selectedTask =
    traceItems.find(item => item.task_id === selectedTaskId) ?? traceItems[0] ?? null

  const flatItems = flatCallsQuery.data?.items ?? []
  const selectedFlatCall =
    flatItems.find(item => item.call_id === selectedFlatCallId) ?? flatItems[0] ?? null

  const auditColumns: ColumnsType<AuditRecordItem> = [
    {
      title: "发生时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 158,
      render: (val: string) => <span className={styles.monoText}>{formatTime(val)}</span>,
    },
    { title: "操作人", dataIndex: "actor_name", key: "actor_name", width: 100 },
    { title: "操作事件", dataIndex: "action", key: "action" },
    {
      title: "关联资源",
      key: "resource",
      width: 150,
      render: (_val, row) => (
        <span className={styles.monoText}>
          {row.resource_type}#{row.resource_id}
        </span>
      ),
    },
    {
      title: "结果",
      key: "result",
      width: 80,
      render: () => (
        <span className={`${styles.statusPill} ${styles.pillSuccess}`}>成功</span>
      ),
    },
    {
      title: "Trace ID",
      dataIndex: "trace_id",
      key: "trace_id",
      width: 145,
      render: (val?: string | null) =>
        val ? <span className={styles.monoText}>{val}</span> : "—",
    },
    {
      title: "操作",
      key: "navigate",
      width: 96,
      render: (_val, row) => {
        const target = resolveResourcePath(row.resource_type, row.resource_id)
        return target ? (
          <Link
            className={styles.inlineLink}
            to={target}
            onClick={event => event.stopPropagation()}
          >
            查看详情
          </Link>
        ) : (
          "—"
        )
      },
    },
  ]

  const traceColumns: ColumnsType<AgentTaskTraceItem> = [
    {
      title: "时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 158,
      render: (val: string) => <span className={styles.monoText}>{formatTime(val)}</span>,
    },
    {
      title: "任务号",
      dataIndex: "task_no",
      key: "task_no",
      width: 86,
      render: (val: string) => <span className={styles.monoText}>{val}</span>,
    },
    { title: "任务类型", dataIndex: "task_type", key: "task_type", width: 145 },
    {
      title: "工具调用",
      key: "tools",
      width: 90,
      render: (_val, row) => `${row.tool_calls.length} 次`,
    },
    {
      title: "总耗时",
      dataIndex: "total_duration_ms",
      key: "duration",
      width: 90,
      render: (val: number) => <span className={styles.monoText}>{val} ms</span>,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 112,
      render: (val: string) => (
        <span
          className={`${styles.statusPill} ${
            val === "unsupported" || val.endsWith("_blocked")
              ? styles.pillError
              : styles.pillSuccess
          }`}
        >
          {val}
        </span>
      ),
    },
  ]

  const flatColumns: ColumnsType<FlatCallRecordItem> = [
    {
      title: "调用时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 158,
      render: (val: string) => <span className={styles.monoText}>{formatTime(val)}</span>,
    },
    {
      title: "类型",
      dataIndex: "call_type",
      key: "call_type",
      width: 84,
      render: (val: "model" | "tool") => (
        <span className={`${styles.statusPill} ${styles.pillNeutral}`}>
          {val === "model" ? "模型" : "工具"}
        </span>
      ),
    },
    {
      title: "调用目标",
      dataIndex: "target",
      key: "target",
      render: (val: string) => <span className={styles.monoText}>{val}</span>,
    },
    { title: "用途", dataIndex: "purpose", key: "purpose", width: 130 },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (val: string) => (
        <span
          className={`${styles.statusPill} ${
            val === "failed" || val === "unsupported" || val.endsWith("_blocked")
              ? styles.pillError
              : styles.pillSuccess
          }`}
        >
          {val}
        </span>
      ),
    },
    {
      title: "耗时",
      dataIndex: "duration_ms",
      key: "duration_ms",
      width: 86,
      render: (val: number) => <span className={styles.monoText}>{val} ms</span>,
    },
    {
      title: "关联任务",
      dataIndex: "task_no",
      key: "task_no",
      width: 86,
      render: (val: string) => <span className={styles.monoText}>{val}</span>,
    },
    {
      title: "操作",
      key: "detail",
      width: 88,
      render: (_val, row) => (
        <Link
          className={styles.inlineLink}
          to={`/audit/calls/${encodeURIComponent(row.call_id)}`}
          onClick={event => event.stopPropagation()}
        >
          查看详情
        </Link>
      ),
    },
  ]

  return (
    <main className={styles.page}>
      <nav className={styles.breadcrumb} aria-label="面包屑">
        <span>运营工作台</span>
        <span aria-hidden="true">/</span>
        <span>系统管理</span>
        <span aria-hidden="true">/</span>
        <strong aria-current="page">审计与调用记录</strong>
      </nav>
      <div className={styles.headerBar}>
        <div>
          <h1>审计与调用记录</h1>
          <p className={styles.summary}>
            按时间、操作人、资源编号与 Trace ID 追溯「{shopName}」全链路不可变审计与 Agent 工具调用。
          </p>
        </div>
        <div className={styles.traceFilterPill}>
          <Input
            type="date"
            aria-label="按业务日期筛选"
            value={businessDate}
            onChange={event => setBusinessDate(event.target.value)}
            style={{ width: 158 }}
          />
          {businessDate && <Button onClick={() => setBusinessDate("")}>清除日期</Button>}
          <Input
            aria-label="按 Trace ID 串联筛选"
            placeholder="按 Trace ID 串联（如 tr-...）"
            value={traceFilter}
            onChange={event => setTraceFilter(event.target.value)}
            allowClear
            style={{ width: 220 }}
          />
          {traceFilter && (
            <Button onClick={() => setTraceFilter("")}>清除 Trace</Button>
          )}
        </div>
      </div>

      {(auditQuery.error || traceQuery.error || (traceViewMode === "flat" && flatCallsQuery.error)) && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={
            auditQuery.error instanceof ApiError
              ? auditQuery.error.message
              : traceQuery.error instanceof ApiError
                ? traceQuery.error.message
                : flatCallsQuery.error instanceof ApiError
                  ? flatCallsQuery.error.message
                  : "加载审计或调用记录失败"
          }
        />
      )}

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "audit",
            label: "业务审计",
            children: (
              <div className={styles.layoutGrid}>
                <section className={styles.panel}>
                  <div className={styles.toolbar}>
                    <Input
                      className={styles.searchInput}
                      prefix={<SearchOutlined />}
                      placeholder="搜索资源、操作人或 Trace ID"
                      value={auditKeyword}
                      onChange={event => setAuditKeyword(event.target.value)}
                      allowClear
                    />
                    <Select
                      className={styles.filterSelect}
                      aria-label="筛选审计事件类型"
                      value={auditActionFilter}
                      onChange={setAuditActionFilter}
                      options={[
                        { value: "all", label: "全部事件类型" },
                        { value: "promotion", label: "促销相关" },
                        { value: "approval", label: "审批裁决" },
                        { value: "price_change", label: "调价相关" },
                        { value: "refund", label: "售后退款" },
                        { value: "job", label: "任务重试/死信" },
                        { value: "sandbox", label: "沙箱操作" },
                        { value: "permission", label: "成员权限" },
                      ]}
                    />
                    <span className={styles.tableCount}>共 {auditQuery.data?.total ?? 0} 条记录</span>
                  </div>
                  <Table
                    className={styles.table}
                    rowKey="id"
                    columns={auditColumns}
                    dataSource={auditItems}
                    loading={auditQuery.isLoading}
                    pagination={false}
                    rowClassName={row => (selectedAudit?.id === row.id ? styles.selectedRow : "")}
                    onRow={row => ({ onClick: () => setSelectedAuditId(row.id) })}
                  />
                </section>

                <div className={styles.sideStack}>
                  <aside className={styles.sideCard} aria-label="审计事件详情">
                    <div className={styles.sideHeader}>
                      <h2>事件详情</h2>
                      <span className={`${styles.statusPill} ${styles.pillNeutral}`}>不可变审计</span>
                    </div>
                    {selectedAudit ? (
                      <div className={styles.detailBody}>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>操作事件</span>
                          <span className={styles.metaValue}>{selectedAudit.action}</span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>关联资源</span>
                          <span className={`${styles.metaValue} ${styles.monoText}`}>
                            {selectedAudit.resource_type}#{selectedAudit.resource_id}
                          </span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>操作人 / 所属店铺</span>
                          <span className={styles.metaValue}>
                            {selectedAudit.actor_name} · {selectedAudit.shop_name}
                          </span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>全链路 Trace ID</span>
                          <span className={`${styles.metaValue} ${styles.monoText}`}>
                            {selectedAudit.trace_id ?? "未绑定"}
                          </span>
                        </div>
                        {selectedAudit.trace_id && (
                          <div>
                            <Button
                              size="small"
                              onClick={() => setTraceFilter(selectedAudit.trace_id ?? "")}
                            >
                              串联筛选此 Trace
                            </Button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className={styles.detailBody}>暂无匹配审计记录。</div>
                    )}
                  </aside>

                  {selectedAudit && (
                    <section className={styles.sideCard}>
                      <div className={styles.sideHeader}>
                        <h2>执行前后</h2>
                      </div>
                      <div className={styles.detailBody}>
                        <div className={styles.diffGrid}>
                          <div className={styles.diffBox}>
                            <p className={styles.diffBoxTitle}>变更前</p>
                            <pre className={styles.diffPre}>
                              {formatJsonBlock(selectedAudit.before_json)}
                            </pre>
                          </div>
                          <div className={styles.diffBox}>
                            <p className={styles.diffBoxTitle}>变更后</p>
                            <pre className={styles.diffPre}>
                              {formatJsonBlock(selectedAudit.after_json)}
                            </pre>
                          </div>
                        </div>
                      </div>
                    </section>
                  )}
                </div>
              </div>
            ),
          },
          {
            key: "traces",
            label: "工具与模型调用",
            children: (
              <div className={styles.layoutGrid}>
                <section className={styles.panel}>
                  <div className={styles.toolbar}>
                    <Input
                      className={styles.searchInput}
                      prefix={<SearchOutlined />}
                      placeholder="搜索任务类型、模型或 Trace ID"
                      value={traceKeyword}
                      onChange={event => setTraceKeyword(event.target.value)}
                      allowClear
                    />
                    <div className={styles.viewSwitch} role="group" aria-label="调用视图切换">
                      <Button
                        size="small"
                        type={traceViewMode === "traces" ? "primary" : "default"}
                        onClick={() => setTraceViewMode("traces")}
                      >
                        按任务聚合
                      </Button>
                      <Button
                        size="small"
                        type={traceViewMode === "flat" ? "primary" : "default"}
                        onClick={() => setTraceViewMode("flat")}
                      >
                        平铺单次调用
                      </Button>
                    </div>
                    {traceViewMode === "traces" ? (
                      <Select
                        className={styles.filterSelect}
                        aria-label="筛选调用类型"
                        value={taskTypeFilter}
                        onChange={setTaskTypeFilter}
                        options={[
                          { value: "all", label: "全部任务类型" },
                          { value: "analytics_research", label: "多步只读分析" },
                          { value: "knowledge_qa", label: "知识库问答" },
                          { value: "promotion_preview", label: "促销预览" },
                          { value: "promotion_submit", label: "促销送审" },
                          { value: "price_change_preview", label: "调价预览" },
                          { value: "refund_preview", label: "退款预览" },
                          { value: "sales_query", label: "单品销量查询" },
                        ]}
                      />
                    ) : (
                      <>
                        <Select
                          className={styles.filterSelect}
                          aria-label="筛选单次调用类型"
                          value={flatCallType}
                          onChange={setFlatCallType}
                          options={[
                            { value: "all", label: "全部调用类型" },
                            { value: "model", label: "模型调用" },
                            { value: "tool", label: "工具调用" },
                          ]}
                        />
                        <Select
                          className={styles.filterSelect}
                          aria-label="筛选调用状态"
                          value={flatStatus}
                          onChange={setFlatStatus}
                          options={[
                            { value: "all", label: "全部调用状态" },
                            { value: "completed", label: "已完成" },
                            { value: "failed", label: "执行失败" },
                            { value: "blocked", label: "已被拦截" },
                          ]}
                        />
                      </>
                    )}
                    <span className={styles.tableCount}>
                      共{" "}
                      {traceViewMode === "traces"
                        ? traceQuery.data?.total ?? 0
                        : flatCallsQuery.data?.total ?? 0}{" "}
                      条记录
                    </span>
                  </div>
                  {traceViewMode === "traces" ? (
                    <Table
                      className={styles.table}
                      rowKey="task_id"
                      columns={traceColumns}
                      dataSource={traceItems}
                      loading={traceQuery.isLoading}
                      pagination={false}
                      rowClassName={row =>
                        selectedTask?.task_id === row.task_id ? styles.selectedRow : ""
                      }
                      onRow={row => ({ onClick: () => setSelectedTaskId(row.task_id) })}
                    />
                  ) : (
                    <Table
                      className={styles.table}
                      rowKey="call_id"
                      columns={flatColumns}
                      dataSource={flatItems}
                      loading={flatCallsQuery.isLoading}
                      pagination={false}
                      rowClassName={row =>
                        selectedFlatCall?.call_id === row.call_id ? styles.selectedRow : ""
                      }
                      onRow={row => ({ onClick: () => setSelectedFlatCallId(row.call_id) })}
                    />
                  )}
                </section>

                <div className={styles.sideStack}>
                  {traceViewMode === "traces" ? (
                    <aside className={styles.sideCard} aria-label="调用摘要">
                      <div className={styles.sideHeader}>
                        <h2>调用摘要</h2>
                        <span className={`${styles.statusPill} ${styles.pillSuccess}`}>只读记录</span>
                      </div>
                      {selectedTask ? (
                        <div className={styles.detailBody}>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>关联任务 / 发起人</span>
                            <span className={styles.metaValue}>
                              <span className={styles.monoText}>{selectedTask.task_no}</span> ·{" "}
                              {selectedTask.actor_name}
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>模型执行审计（后端 .env 托管）</span>
                            <span className={`${styles.metaValue} ${styles.monoText}`}>
                              {selectedTask.llm_provider ?? "—"} / {selectedTask.model_name ?? "—"}
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>提问摘要</span>
                            <span className={styles.metaValue}>
                              {selectedTask.user_message || "—"}
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>Trace ID</span>
                            <span className={`${styles.metaValue} ${styles.monoText}`}>
                              {selectedTask.trace_id ?? "未绑定"}
                            </span>
                          </div>
                          {selectedTask.trace_id && (
                            <div>
                              <Button
                                size="small"
                                onClick={() => setTraceFilter(selectedTask.trace_id ?? "")}
                              >
                                按此 Trace 串联审计
                              </Button>
                            </div>
                          )}
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>
                              工具调用链（{selectedTask.tool_calls.length} 次）
                            </span>
                            {selectedTask.tool_calls.length === 0 ? (
                              <span className={styles.metaValue}>本轮未调用业务工具</span>
                            ) : (
                              <ul className={styles.toolCallList}>
                                {selectedTask.tool_calls.map(call => (
                                  <li key={call.id} className={styles.toolCallItem}>
                                    <div className={styles.toolCallTop}>
                                      <span className={styles.monoText}>{call.tool_name}</span>
                                      <span className={styles.monoText}>
                                        {call.duration_ms ?? 0} ms · {call.status}
                                      </span>
                                    </div>
                                    <div className={styles.toolCallSummary}>
                                      {call.error
                                        ? `错误：${call.error}`
                                        : JSON.stringify(call.response_summary ?? {})}
                                    </div>
                                    <div style={{ marginTop: 6 }}>
                                      <Link
                                        className={styles.inlineLink}
                                        to={`/audit/calls/${encodeURIComponent(`tool-${call.id}`)}`}
                                      >
                                        查看调用详情
                                      </Link>
                                    </div>
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        </div>
                      ) : (
                        <div className={styles.detailBody}>暂无 Agent 调用记录。</div>
                      )}
                    </aside>
                  ) : (
                    <aside className={styles.sideCard} aria-label="单次调用摘要">
                      <div className={styles.sideHeader}>
                        <h2>单次调用摘要</h2>
                        <span className={`${styles.statusPill} ${styles.pillNeutral}`}>
                          明细追踪
                        </span>
                      </div>
                      {selectedFlatCall ? (
                        <div className={styles.detailBody}>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>调用编号 / 目标</span>
                            <span className={`${styles.metaValue} ${styles.monoText}`}>
                              {selectedFlatCall.call_id} · {selectedFlatCall.target}
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>用途 / 关联任务</span>
                            <span className={styles.metaValue}>
                              {selectedFlatCall.purpose} ·{" "}
                              <span className={styles.monoText}>{selectedFlatCall.task_no}</span>
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>耗时 / 状态</span>
                            <span className={`${styles.metaValue} ${styles.monoText}`}>
                              {selectedFlatCall.duration_ms} ms · {selectedFlatCall.status}
                            </span>
                          </div>
                          <div className={styles.metaRow}>
                            <span className={styles.metaLabel}>执行摘要</span>
                            <span className={styles.metaValue}>
                              {selectedFlatCall.error
                                ? `错误：${selectedFlatCall.error}`
                                : selectedFlatCall.summary || "—"}
                            </span>
                          </div>
                          <div>
                            <Link
                              className={styles.inlineLink}
                              to={`/audit/calls/${encodeURIComponent(selectedFlatCall.call_id)}`}
                            >
                              打开调用详情页
                            </Link>
                          </div>
                        </div>
                      ) : (
                        <div className={styles.detailBody}>暂无平铺调用记录。</div>
                      )}
                    </aside>
                  )}

                  <section className={styles.sideCard}>
                    <div className={styles.sideHeader}>
                      <h2>记录边界</h2>
                    </div>
                    <div className={styles.detailBody}>
                      <div className={styles.noticeBox}>
                        仅显示排障所需摘要，不展示敏感请求正文或密钥，也不提供运行期模型渠道切换控件。
                      </div>
                    </div>
                  </section>
                </div>
              </div>
            ),
          },
        ]}
      />
    </main>
  )
}

export default function AuditPage({ shopName, ...auth }: ShopReadProps & { shopName: string }) {
  const { callId } = useParams<{ callId?: string }>()
  if (callId) {
    return <CallDetailView callId={callId} shopName={shopName} {...auth} />
  }
  return <AuditListView shopName={shopName} {...auth} />
}
