import { SearchOutlined } from "@ant-design/icons"
import { Input, Modal, Spin } from "antd"
import { useState } from "react"
import { useNavigate } from "react-router-dom"

import { useWorkspaceSearchQuery, type WorkspaceSearchItem } from "../api/queries"
import type { ShopReadProps } from "../auth"
import styles from "./GlobalSearchModal.module.css"

const KIND_LABELS: Record<WorkspaceSearchItem["kind"], string> = {
  sku: "商品 SKU",
  order: "订单",
  promotion: "促销活动",
  approval: "审批单",
  job: "后台任务",
}

const QUICK_ROUTES = [
  { label: "商品与 SKU", path: "/catalog" },
  { label: "促销管理", path: "/promotions" },
  { label: "订单售后", path: "/orders" },
  { label: "审批中心", path: "/approvals" },
  { label: "任务中心", path: "/tasks" },
]

export default function GlobalSearchModal({
  open,
  onClose,
  searchAuth,
}: {
  open: boolean
  onClose: () => void
  searchAuth?: ShopReadProps | null
}) {
  const navigate = useNavigate()
  const [keyword, setKeyword] = useState("")
  const query = useWorkspaceSearchQuery(searchAuth, keyword, open)
  const items = query.data?.items ?? []

  function jumpTo(path: string) {
    onClose()
    setKeyword("")
    navigate(path)
  }

  return (
    <Modal
      title="全局快捷搜索"
      open={open}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      width={560}
    >
      <Input
        className={styles.searchInput}
        aria-label="全局搜索关键词"
        prefix={<SearchOutlined aria-hidden="true" />}
        placeholder="输入 SKU 编码、商品名、订单号、促销单号或任务号…"
        value={keyword}
        autoFocus
        allowClear
        onChange={event => setKeyword(event.target.value)}
      />

      {!keyword.trim() ? (
        <div>
          <p className={styles.emptyHint} style={{ textAlign: "left", padding: "4px 0" }}>
            当前店铺快捷入口（也支持直接输入 SKU-001、ORD-、PRM-、APR- 或 JOB- 检索）：
          </p>
          <div className={styles.quickRow}>
            {QUICK_ROUTES.map(route => (
              <button
                key={route.path}
                type="button"
                className={styles.quickBtn}
                onClick={() => jumpTo(route.path)}
              >
                {route.label}
              </button>
            ))}
          </div>
        </div>
      ) : query.isPending ? (
        <div className={styles.emptyHint}>
          <Spin size="small" /> 正在当前店铺检索…
        </div>
      ) : items.length === 0 ? (
        <div className={styles.emptyHint}>当前店铺内没有匹配「{keyword.trim()}」的记录。</div>
      ) : (
        <ul className={styles.resultList} aria-label="全局搜索结果">
          {items.map(item => (
            <li key={`${item.kind}-${item.id}`}>
              <button
                type="button"
                className={styles.resultItem}
                onClick={() => jumpTo(item.path)}
              >
                <div className={styles.resultLeft}>
                  <strong>{item.title}</strong>
                  <span>{item.subtitle} · 状态：{item.status}</span>
                </div>
                <span className={styles.kindBadge}>{KIND_LABELS[item.kind]}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  )
}
