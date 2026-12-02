import { useQueryClient } from "@tanstack/react-query"
import { Alert, App as AntApp, Button, Input, InputNumber, Modal, Select, Table } from "antd"
import type { ColumnsType } from "antd/es/table"
import { useState } from "react"
import { useNavigate } from "react-router-dom"

import { ApiError } from "../../api/client"
import {
  createSandboxFaultRequest,
  disableSandboxFaultRequest,
  triggerSandboxSeedRequest,
  updateSandboxClockRequest,
  useSandboxStatus,
  type FaultScenario,
  type SandboxOperationLogItem,
} from "../../api/queries"
import type { ApiAuthProps } from "../../auth"
import styles from "./index.module.css"

const SCENARIO_OPTIONS: { value: FaultScenario; label: string }[] = [
  { value: "worker_transient_error", label: "Worker 暂态故障（重试→死信队列）" },
  { value: "worker_non_retryable_error", label: "Worker 不可恢复异常（直入 DLQ）" },
  { value: "rerank_timeout", label: "知识库 Rerank 超时降级" },
]

function scenarioLabel(value: FaultScenario) {
  return SCENARIO_OPTIONS.find(item => item.value === value)?.label ?? value
}

export default function SandboxPage({
  isOrgAdmin,
  sandboxMode,
  onBusinessDateChanged,
  ...auth
}: ApiAuthProps & {
  isOrgAdmin: boolean
  sandboxMode: boolean
  onBusinessDateChanged?: (nextDate: string) => void
}) {
  const { message } = AntApp.useApp()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const [scenario, setScenario] = useState<FaultScenario>("worker_transient_error")
  const [targetJobNo, setTargetJobNo] = useState("")
  const [targetResourceType, setTargetResourceType] = useState<string>("all")
  const [remainingHits, setRemainingHits] = useState<number>(3)
  const [customDate, setCustomDate] = useState("2026-11-22")
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [samplesOpen, setSamplesOpen] = useState(false)

  const canAccess = isOrgAdmin && sandboxMode
  const statusQuery = useSandboxStatus(auth, canAccess)

  if (!canAccess) {
    return (
      <main className={styles.page}>
        <nav className={styles.breadcrumb} aria-label="面包屑">
          <span>运营工作台</span>
          <span aria-hidden="true">/</span>
          <span>系统管理</span>
          <span aria-hidden="true">/</span>
          <strong aria-current="page">无权访问沙箱管理</strong>
        </nav>
        <div className={styles.headerBar}>
          <div>
            <h1>无权访问沙箱管理</h1>
            <p className={styles.summary}>
              {sandboxMode
                ? "当前身份不具备组织管理员权限，不可执行本地测试数据初始化或故障模拟。"
                : "当前运行环境已关闭沙箱模式（SANDBOX_MODE=false）。"}
            </p>
          </div>
          <Button onClick={() => navigate("/approvals")}>返回审批中心</Button>
        </div>
        <div className={styles.deniedGrid}>
          <section className={styles.deniedCard}>
            <h2>访问被拒绝</h2>
            <div className={styles.deniedBanner} role="alert">
              <strong>没有沙箱管理权限</strong>
              本地测试数据初始化及故障模拟仅组织管理员可操作。当前账号未运行任何沙箱操作。
            </div>
            <Button type="primary" onClick={() => navigate("/approvals")}>
              返回我的审批队列
            </Button>
          </section>
          <aside className={styles.deniedCard}>
            <h2>你仍可以</h2>
            <p className={styles.summary}>
              在已授权的店铺内参与审批演练、发起 Agent 对话，或查看有权限的任务与通知。
            </p>
          </aside>
        </div>
      </main>
    )
  }

  const statusData = statusQuery.data

  async function handleSeed() {
    setActionError(null)
    setBusyAction("seed")
    try {
      const res = await triggerSandboxSeedRequest(auth)
      await queryClient.invalidateQueries({ queryKey: ["sandbox", "status"] })
      onBusinessDateChanged?.(res.status.business_date)
      message?.success?.(res.message)
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "沙箱数据初始化失败。")
    } finally {
      setBusyAction(null)
    }
  }

  async function handleClockUpdate(payload: {
    action: "set" | "advance" | "reset"
    business_date?: string
    advance_days?: number
  }) {
    setActionError(null)
    setBusyAction("clock")
    try {
      const next = await updateSandboxClockRequest(auth, payload)
      await queryClient.invalidateQueries({ queryKey: ["sandbox", "status"] })
      onBusinessDateChanged?.(next.business_date)
      message?.success?.(`沙箱业务日期已更新为 ${next.business_date}`)
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "调整沙箱业务日期失败。")
    } finally {
      setBusyAction(null)
    }
  }

  async function handleCreateFault() {
    setActionError(null)
    setBusyAction("fault")
    try {
      await createSandboxFaultRequest(auth, {
        scenario,
        target_job_no: targetJobNo.trim() || undefined,
        target_resource_type: targetResourceType === "all" ? undefined : targetResourceType,
        remaining_hits: remainingHits,
      })
      await queryClient.invalidateQueries({ queryKey: ["sandbox", "status"] })
      message?.success?.("已启动持久化沙箱故障注入规则")
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "创建故障规则失败。")
    } finally {
      setBusyAction(null)
    }
  }

  async function handleDisableFault(ruleId: number) {
    setActionError(null)
    setBusyAction(`disable-${ruleId}`)
    try {
      await disableSandboxFaultRequest(auth, ruleId)
      await queryClient.invalidateQueries({ queryKey: ["sandbox", "status"] })
      message?.success?.(`已停用故障规则 #${ruleId}`)
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "停用故障规则失败。")
    } finally {
      setBusyAction(null)
    }
  }

  const opColumns: ColumnsType<SandboxOperationLogItem> = [
    {
      title: "时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 148,
      render: (val: string) => (
        <span className={styles.monoText}>{val.slice(0, 19).replace("T", " ")}</span>
      ),
    },
    { title: "操作摘要", dataIndex: "summary", key: "summary" },
    {
      title: "结果",
      key: "result",
      width: 82,
      render: () => <span className={styles.statusPill}>已记录</span>,
    },
    { title: "操作人", dataIndex: "actor_name", key: "actor_name", width: 96 },
  ]

  const activeRules = (statusData?.fault_rules ?? []).filter(rule => rule.enabled)

  return (
    <main className={styles.page}>
      <nav className={styles.breadcrumb} aria-label="面包屑">
        <span>运营工作台</span>
        <span aria-hidden="true">/</span>
        <span>系统管理</span>
        <span aria-hidden="true">/</span>
        <strong aria-current="page">沙箱管理</strong>
      </nav>
      <div className={styles.headerBar}>
        <div>
          <h1>沙箱管理</h1>
          <p className={styles.summary}>准备可复现的演示数据、推进业务日期与注入故障，验证审批、执行与恢复流程。</p>
        </div>
        <span className={styles.envBadge}>本地环境</span>
      </div>

      {statusQuery.error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={statusQuery.error instanceof ApiError ? statusQuery.error.message : "加载沙箱状态失败"}
        />
      )}
      {actionError && (
        <Alert type="error" showIcon style={{ marginBottom: 14 }} message={actionError} />
      )}

      <div className={styles.layoutGrid}>
        <div className={styles.columnStack}>
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <h2>测试数据初始化与动态时钟</h2>
              <span className={styles.cardTag}>仅管理员</span>
            </div>
            <div className={styles.cardBody}>
              <div className={styles.metaGrid}>
                <div className={styles.metaItem}>
                  <span className={styles.metaLabel}>当前业务日期</span>
                  <span className={styles.metaValue}>
                    {statusData?.business_date ?? "2026-11-21"}
                  </span>
                </div>
                <div className={styles.metaItem}>
                  <span className={styles.metaLabel}>店铺时区</span>
                  <span className={styles.metaValue}>{statusData?.timezone ?? "Asia/Shanghai"}</span>
                </div>
                <div className={styles.metaItem}>
                  <span className={styles.metaLabel}>环境模式</span>
                  <span className={styles.metaValue}>
                    {statusData?.environment_label ?? "本地业务沙箱"}
                  </span>
                </div>
                <div className={styles.metaItem}>
                  <span className={styles.metaLabel}>基准业务日</span>
                  <span className={styles.metaValue}>
                    {statusData?.default_business_date ?? "2026-11-21"}
                  </span>
                </div>
              </div>

              {statusData && (
                <div className={styles.statsRow} aria-label="沙箱数据统计">
                  <span className={styles.statChip}>店铺 {statusData.stats.shops}</span>
                  <span className={styles.statChip}>SKU {statusData.stats.skus}</span>
                  <span className={styles.statChip}>订单 {statusData.stats.orders}</span>
                  <span className={styles.statChip}>促销 {statusData.stats.promotions}</span>
                  <span className={styles.statChip}>审批 {statusData.stats.approvals}</span>
                  <span className={styles.statChip}>任务 {statusData.stats.jobs}</span>
                  <span className={styles.statChip}>知识文档 {statusData.stats.knowledge_docs}</span>
                </div>
              )}

              <div className={styles.buttonRow}>
                <Button
                  type="primary"
                  loading={busyAction === "seed"}
                  onClick={() => {
                    void handleSeed()
                  }}
                >
                  初始化测试数据
                </Button>
                <Button onClick={() => setSamplesOpen(true)}>查看预置样例</Button>
                <Button
                  loading={busyAction === "clock"}
                  onClick={() => {
                    void handleClockUpdate({ action: "advance", advance_days: 1 })
                  }}
                >
                  推进 1 天
                </Button>
                <Button
                  loading={busyAction === "clock"}
                  onClick={() => {
                    void handleClockUpdate({ action: "advance", advance_days: 3 })
                  }}
                >
                  推进 3 天
                </Button>
                <Button
                  loading={busyAction === "clock"}
                  onClick={() => {
                    void handleClockUpdate({ action: "reset" })
                  }}
                >
                  重置基准日
                </Button>
              </div>

              <div className={styles.clockControls}>
                <span className={styles.metaLabel}>指定日期：</span>
                <Input
                  aria-label="指定沙箱业务日期"
                  type="date"
                  value={customDate}
                  onChange={event => setCustomDate(event.target.value)}
                  style={{ width: 156 }}
                />
                <Button
                  size="small"
                  loading={busyAction === "clock"}
                  onClick={() => {
                    void handleClockUpdate({ action: "set", business_date: customDate })
                  }}
                >
                  应用日期
                </Button>
              </div>
            </div>
          </section>

          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <h2>最近操作</h2>
              <span className={styles.cardTag}>
                {statusData?.recent_operations.length ?? 0} 条记录
              </span>
            </div>
            <Table
              className={styles.table}
              rowKey="id"
              columns={opColumns}
              dataSource={statusData?.recent_operations ?? []}
              loading={statusQuery.isLoading}
              pagination={false}
            />
          </section>
        </div>

        <div className={styles.columnStack}>
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <h2>故障模拟</h2>
              <span className={styles.cardTag}>{activeRules.length} 条生效中</span>
            </div>
            <div className={styles.cardBody}>
              <div className={styles.fieldRow}>
                <label>模拟场景</label>
                <Select
                  aria-label="选择故障模拟场景"
                  value={scenario}
                  onChange={setScenario}
                  options={SCENARIO_OPTIONS}
                />
              </div>
              {scenario !== "rerank_timeout" && (
                <>
                  <div className={styles.fieldRow}>
                    <label htmlFor="fault-job-no">目标任务编号（可选，留空匹配全部）</label>
                    <Input
                      id="fault-job-no"
                      placeholder="例如 JOB-20261121-01"
                      value={targetJobNo}
                      onChange={event => setTargetJobNo(event.target.value)}
                    />
                  </div>
                  <div className={styles.fieldRow}>
                    <label>目标业务资源（可选）</label>
                    <Select
                      aria-label="选择目标业务资源"
                      value={targetResourceType}
                      onChange={setTargetResourceType}
                      options={[
                        { value: "all", label: "全部异步任务" },
                        { value: "promotion", label: "促销任务 (promotion)" },
                        { value: "refund", label: "退款任务 (refund)" },
                        { value: "price_change", label: "调价任务 (price_change)" },
                      ]}
                    />
                  </div>
                </>
              )}
              <div className={styles.fieldRow}>
                <label htmlFor="fault-hits">触发次数（-1 表示持续生效）</label>
                <InputNumber
                  id="fault-hits"
                  min={-1}
                  max={20}
                  value={remainingHits}
                  onChange={val => setRemainingHits(val ?? 1)}
                  style={{ width: "100%" }}
                />
              </div>

              <div className={styles.warningNote}>
                仅影响本地沙箱任务与 RAG 精排，触发与重试结果均会写入审计日志。
              </div>

              <div className={styles.buttonRow}>
                <Button
                  type="primary"
                  loading={busyAction === "fault"}
                  onClick={() => {
                    void handleCreateFault()
                  }}
                >
                  运行模拟
                </Button>
                <Button onClick={() => navigate("/tasks")}>查看任务恢复</Button>
              </div>

              {activeRules.length > 0 && (
                <ul className={styles.ruleList} aria-label="当前生效故障规则">
                  {activeRules.map(rule => (
                    <li key={rule.id} className={styles.ruleItem}>
                      <div className={styles.ruleInfo}>
                        <strong>{scenarioLabel(rule.scenario)}</strong>
                        <span className={styles.ruleMeta}>
                          目标：{rule.target_job_no ?? rule.target_resource_type ?? "全范围"} · 剩余{" "}
                          {rule.remaining_hits === -1 ? "持续" : `${rule.remaining_hits} 次`}
                        </span>
                      </div>
                      <Button
                        size="small"
                        loading={busyAction === `disable-${rule.id}`}
                        onClick={() => {
                          void handleDisableFault(rule.id)
                        }}
                      >
                        停用
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <h2>安全边界</h2>
            </div>
            <div className={styles.cardBody}>
              <div className={styles.noticeBox}>
                沙箱不连接真实电商、支付或物流系统；所有时间推进与故障注入仅持久化在本机沙箱库中。
              </div>
            </div>
          </section>
        </div>
      </div>
      <Modal
        title="沙箱预置演示样例"
        open={samplesOpen}
        onCancel={() => setSamplesOpen(false)}
        footer={[
          <Button key="close" type="primary" onClick={() => setSamplesOpen(false)}>关闭</Button>,
        ]}
      >
        <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.8 }}>
          <li><strong>正常促销达标：</strong><code>SKU-001</code>（可售 300 件 ≥ 100 件门槛，近 7 天销量 120 件）</li>
          <li><strong>低库存预警与拦截：</strong><code>SKU-005</code>（硅胶杯盖，可售 18 件 &lt; 30 件预警线，触发低库存通知）</li>
          <li><strong>商品下架复核拦截：</strong><code>SKU-022</code>（随行杯套已下架，审批后排期触发业务复核失败）</li>
          <li><strong>时段冲突样例：</strong>同一店铺同 SKU 重叠促销时间窗将返回 <code>409 PROMOTION_SCHEDULE_CONFLICT</code></li>
          <li><strong>订单异常与重复退款防护：</strong><code>ORD-20261111-01</code> / <code>ORD-20261111-02</code> 及在途退款互斥校验</li>
          <li><strong>知识库检索隔离样例：</strong><code>DOC-001 ~ DOC-005</code>（含已索引、索引中与角色可见范围边界）</li>
        </ul>
      </Modal>
    </main>
  )
}
