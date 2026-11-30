import { SearchOutlined } from "@ant-design/icons"
import { Alert, Button, Input, Select, Table, Tabs } from "antd"
import type { ColumnsType } from "antd/es/table"
import { useState } from "react"

import { ApiError } from "../../api/client"
import {
  useShopAgentTraces,
  useShopAuditLogs,
  type AgentTaskTraceItem,
  type AuditRecordItem,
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

export default function AuditPage({ shopName, ...auth }: ShopReadProps & { shopName: string }) {
  const [activeTab, setActiveTab] = useState("audit")
  const [traceFilter, setTraceFilter] = useState("")
  const [auditKeyword, setAuditKeyword] = useState("")
  const [auditActionFilter, setAuditActionFilter] = useState("all")
  const [selectedAuditId, setSelectedAuditId] = useState<number | null>(null)

  const [traceKeyword, setTraceKeyword] = useState("")
  const [taskTypeFilter, setTaskTypeFilter] = useState("all")
  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(null)

  const auditQuery = useShopAuditLogs(auth, {
    action: auditActionFilter === "all" ? undefined : auditActionFilter,
    keyword: auditKeyword,
    traceId: traceFilter,
  })
  const traceQuery = useShopAgentTraces(auth, {
    taskType: taskTypeFilter === "all" ? undefined : taskTypeFilter,
    keyword: traceKeyword,
    traceId: traceFilter,
  })

  const auditItems = auditQuery.data?.items ?? []
  const selectedAudit =
    auditItems.find(item => item.id === selectedAuditId) ?? auditItems[0] ?? null

  const traceItems = traceQuery.data?.items ?? []
  const selectedTask =
    traceItems.find(item => item.task_id === selectedTaskId) ?? traceItems[0] ?? null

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
      title: "Trace ID",
      dataIndex: "trace_id",
      key: "trace_id",
      width: 145,
      render: (val?: string | null) =>
        val ? <span className={styles.monoText}>{val}</span> : "—",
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
            aria-label="按 Trace ID 串联筛选"
            placeholder="按 Trace ID 串联（如 tr-...）"
            value={traceFilter}
            onChange={event => setTraceFilter(event.target.value)}
            allowClear
            style={{ width: 240 }}
          />
          {traceFilter && (
            <Button onClick={() => setTraceFilter("")}>清除 Trace</Button>
          )}
        </div>
      </div>

      {(auditQuery.error || traceQuery.error) && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={
            auditQuery.error instanceof ApiError
              ? auditQuery.error.message
              : traceQuery.error instanceof ApiError
                ? traceQuery.error.message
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
                    <span className={styles.tableCount}>共 {traceQuery.data?.total ?? 0} 条记录</span>
                  </div>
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
                </section>

                <div className={styles.sideStack}>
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
                          <span className={styles.metaValue}>{selectedTask.user_message || "—"}</span>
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
                          <span className={styles.metaLabel}>工具调用链（{selectedTask.tool_calls.length} 次）</span>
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
