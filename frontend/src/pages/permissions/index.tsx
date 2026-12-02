import { PlusOutlined, SearchOutlined } from "@ant-design/icons"
import { useQueryClient } from "@tanstack/react-query"
import { Alert, App as AntApp, Button, Input, Modal, Radio, Select, Table, Tabs } from "antd"
import type { ColumnsType } from "antd/es/table"
import { useState } from "react"
import { useNavigate } from "react-router-dom"

import { ApiError } from "../../api/client"
import {
  createOrgMemberRequest,
  updateOrgMemberRequest,
  useOrgMembers,
  useOrgShops,
  type OrgMemberItem,
  type OrgRole,
  type OrgShopOverviewItem,
} from "../../api/queries"
import type { ApiAuthProps } from "../../auth"
import styles from "./index.module.css"

const ROLE_OPTIONS: { value: OrgRole; label: string }[] = [
  { value: "operator", label: "运营" },
  { value: "approver", label: "审批员" },
  { value: "admin", label: "管理员" },
]

export default function PermissionsPage({
  isOrgAdmin,
  ...auth
}: ApiAuthProps & { isOrgAdmin: boolean }) {
  const { message } = AntApp.useApp()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState("members")
  const [keyword, setKeyword] = useState("")
  const [roleFilter, setRoleFilter] = useState<string>("all")
  const [shopFilter, setShopFilter] = useState<number | undefined>(undefined)
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null)

  const [createOpen, setCreateOpen] = useState(false)
  const [createUsername, setCreateUsername] = useState("")
  const [createName, setCreateName] = useState("")
  const [createPassword, setCreatePassword] = useState("")
  const [createRole, setCreateRole] = useState<OrgRole>("operator")
  const [createScopeType, setCreateScopeType] = useState<"org" | "shops">("shops")
  const [createShopIds, setCreateShopIds] = useState<number[]>([])
  const [submitting, setSubmitting] = useState(false)

  const [editMember, setEditMember] = useState<OrgMemberItem | null>(null)
  const [editRole, setEditRole] = useState<OrgRole>("operator")
  const [editScopeType, setEditScopeType] = useState<"org" | "shops">("shops")
  const [editShopIds, setEditShopIds] = useState<number[]>([])
  const [editStatus, setEditStatus] = useState<"active" | "disabled">("active")
  const [actionError, setActionError] = useState<string | null>(null)
  const [recentChange, setRecentChange] = useState<{
    name: string
    roleLabel: string
    before: string
    after: string
    auditId: number
  } | null>(null)

  const membersQuery = useOrgMembers(
    auth,
    { keyword, role: roleFilter, shopId: shopFilter },
    isOrgAdmin,
  )
  const shopsQuery = useOrgShops(auth, isOrgAdmin)

  if (!isOrgAdmin) {
    return (
      <main className={styles.page}>
        <nav className={styles.breadcrumb} aria-label="面包屑">
          <span>运营工作台</span>
          <span aria-hidden="true">/</span>
          <span>系统管理</span>
          <span aria-hidden="true">/</span>
          <strong aria-current="page">用户与店铺权限</strong>
        </nav>
        <div className={styles.headerBar}>
          <div>
            <h1>无权管理组织权限</h1>
            <p className={styles.summary}>组织成员、固定角色与店铺级数据范围仅组织管理员可查看与变更。</p>
          </div>
          <Button onClick={() => navigate("/approvals")}>返回审批中心</Button>
        </div>
        <div className={styles.deniedGrid}>
          <section className={styles.deniedCard}>
            <h2>访问被拒绝</h2>
            <div className={styles.deniedBanner} role="alert">
              <strong>没有组织权限管理权限</strong>
              当前账号不具备组织级管理员角色，无法新增成员或调整店铺范围。
            </div>
            <Button type="primary" onClick={() => navigate("/")}>返回 Agent 对话</Button>
          </section>
          <aside className={styles.deniedCard}>
            <h2>权限规则</h2>
            <p className={styles.summary}>
              店铺运营与审批员仅可在已授权店铺内操作业务，跨店和组织级授权须联系管理员处理。
            </p>
          </aside>
        </div>
      </main>
    )
  }

  const members = membersQuery.data?.items ?? []
  const shops = shopsQuery.data?.items ?? []
  const selectedMember =
    members.find(item => item.user_id === selectedUserId) ?? members[0] ?? null

  function openCreateModal() {
    setActionError(null)
    setCreateUsername("")
    setCreateName("")
    setCreatePassword("")
    setCreateRole("operator")
    setCreateScopeType("shops")
    setCreateShopIds(shops[0] ? [shops[0].id] : [])
    setCreateOpen(true)
  }

  function openEditModal(member: OrgMemberItem) {
    setActionError(null)
    setEditMember(member)
    setEditRole(member.primary_role)
    setEditScopeType(member.scope_type)
    setEditShopIds(member.shop_ids.length > 0 ? member.shop_ids : (shops[0] ? [shops[0].id] : []))
    setEditStatus(member.status === "disabled" ? "disabled" : "active")
  }

  async function handleCreateSubmit() {
    if (!createUsername.trim() || !createName.trim() || createPassword.length < 8) {
      setActionError("请完整填写账号、姓名及至少 8 位初始密码。")
      return
    }
    if (createScopeType === "shops" && createShopIds.length === 0) {
      setActionError("指定店铺授权时请至少选择一家店铺。")
      return
    }
    setActionError(null)
    setSubmitting(true)
    try {
      const created = await createOrgMemberRequest(auth, {
        username: createUsername.trim(),
        name: createName.trim(),
        password: createPassword,
        role: createRole,
        scope_type: createScopeType,
        shop_ids: createScopeType === "org" ? [] : createShopIds,
      })
      setSelectedUserId(created.user_id)
      setCreateOpen(false)
      await queryClient.invalidateQueries({ queryKey: ["org"] })
      message?.success?.(`已新增成员 ${created.name}（${created.username}）`)
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "新增成员失败，请检查输入。")
    } finally {
      setSubmitting(false)
    }
  }

  async function handleEditSubmit() {
    if (!editMember) return
    if (editScopeType === "shops" && editShopIds.length === 0) {
      setActionError("指定店铺授权时请至少选择一家店铺。")
      return
    }
    setActionError(null)
    setSubmitting(true)
    try {
      const updated = await updateOrgMemberRequest(auth, editMember.user_id, {
        role: editRole,
        scope_type: editScopeType,
        shop_ids: editScopeType === "org" ? [] : editShopIds,
        status: editStatus,
      })
      setSelectedUserId(updated.user_id)
      setEditMember(null)
      setRecentChange({
        name: updated.name,
        roleLabel: updated.role_label,
        before: updated.last_change_before ?? editMember.scope_summary,
        after: updated.last_change_after ?? updated.scope_summary,
        auditId: updated.last_audit_id ?? updated.user_id,
      })
      await queryClient.invalidateQueries({ queryKey: ["org"] })
      message?.success?.(`已更新 ${updated.name} 的角色与授权范围`)
    } catch (error) {
      setActionError(error instanceof ApiError ? error.message : "更新成员授权失败。")
    } finally {
      setSubmitting(false)
    }
  }

  const memberColumns: ColumnsType<OrgMemberItem> = [
    {
      title: "成员 / 账号",
      key: "member",
      render: (_val, row) => (
        <div>
          <div className={styles.memberName}>{row.name}</div>
          <div className={styles.memberSub}>{row.username}</div>
        </div>
      ),
    },
    {
      title: "固定角色",
      dataIndex: "role_label",
      key: "role",
      width: 110,
    },
    {
      title: "数据范围",
      dataIndex: "scope_summary",
      key: "scope",
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 90,
      render: (val: string) => (
        <span
          className={`${styles.statusPill} ${val === "active" ? styles.statusActive : styles.statusDisabled}`}
        >
          {val === "active" ? "启用" : "已停用"}
        </span>
      ),
    },
    {
      title: "操作",
      key: "action",
      width: 112,
      render: (_val, row) => (
        <Button
          size="small"
          onClick={event => {
            event.stopPropagation()
            setSelectedUserId(row.user_id)
            openEditModal(row)
          }}
        >
          调整授权
        </Button>
      ),
    },
  ]

  const shopColumns: ColumnsType<OrgShopOverviewItem> = [
    {
      title: "店铺 / 编号",
      key: "name",
      render: (_val, row) => (
        <div>
          <div className={styles.memberName}>{row.name}</div>
          <div className={styles.memberSub}>{row.shop_code || `SHOP-${String(row.id).padStart(3, "0")}`}</div>
        </div>
      ),
    },
    { title: "平台渠道", dataIndex: "platform", key: "platform", width: 100 },
    { title: "店铺时区", dataIndex: "timezone", key: "timezone", width: 136 },
    {
      title: "授权成员数",
      dataIndex: "member_count",
      key: "member_count",
      width: 102,
      render: (v: number) => `${v} 人`,
    },
    {
      title: "SKU 数量",
      dataIndex: "sku_count",
      key: "sku_count",
      width: 92,
      render: (v: number) => `${v} 个`,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 82,
      render: (val: string) => (
        <span
          className={`${styles.statusPill} ${val === "active" ? styles.statusActive : styles.statusDisabled}`}
        >
          {val === "active" ? "启用" : "停用"}
        </span>
      ),
    },
    {
      title: "操作",
      key: "action",
      width: 98,
      render: (_val, row) => (
        <Button
          size="small"
          onClick={() => {
            setShopFilter(row.id)
            setActiveTab("members")
          }}
        >
          查看店铺
        </Button>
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
        <strong aria-current="page">用户与店铺权限</strong>
      </nav>
      <div className={styles.headerBar}>
        <div>
          <h1>用户与店铺权限</h1>
          <p className={styles.summary}>管理组织成员、固定角色与店铺级可见范围，防止跨店或自审越权。</p>
        </div>
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>
          新增成员
        </Button>
      </div>

      {membersQuery.error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={membersQuery.error instanceof ApiError ? membersQuery.error.message : "加载成员列表失败"}
        />
      )}

      {recentChange && (
        <Alert
          type="success"
          showIcon
          closable
          onClose={() => setRecentChange(null)}
          style={{ marginBottom: 14 }}
          message={`成员授权已更新 · ${recentChange.name}（${recentChange.roleLabel}）`}
          description={`变更前：${recentChange.before} → 变更后：${recentChange.after} · 关联审计 AUD-${recentChange.auditId}`}
        />
      )}

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "members",
            label: "成员权限",
            children: (
              <div className={styles.layoutGrid}>
                <section className={styles.panel}>
                  <div className={styles.toolbar}>
                    <Input
                      className={styles.searchInput}
                      prefix={<SearchOutlined />}
                      placeholder="搜索成员或账号"
                      value={keyword}
                      onChange={event => setKeyword(event.target.value)}
                      allowClear
                    />
                    <Select
                      className={styles.filterSelect}
                      aria-label="筛选固定角色"
                      value={roleFilter}
                      onChange={setRoleFilter}
                      options={[
                        { value: "all", label: "全部固定角色" },
                        ...ROLE_OPTIONS,
                      ]}
                    />
                    <Select
                      className={styles.filterSelect}
                      aria-label="筛选店铺范围"
                      value={shopFilter ?? "all"}
                      onChange={val => setShopFilter(val === "all" ? undefined : Number(val))}
                      options={[
                        { value: "all", label: "全部店铺范围" },
                        ...shops.map(s => ({ value: s.id, label: s.name })),
                      ]}
                    />
                    <span className={styles.tableCount}>共 {members.length} 条记录</span>
                  </div>
                  <Table
                    className={styles.table}
                    rowKey="user_id"
                    columns={memberColumns}
                    dataSource={members}
                    loading={membersQuery.isLoading}
                    pagination={false}
                    rowClassName={row =>
                      selectedMember?.user_id === row.user_id ? styles.selectedRow : ""
                    }
                    onRow={row => ({
                      onClick: () => setSelectedUserId(row.user_id),
                    })}
                  />
                </section>

                <div className={styles.sideStack}>
                  <aside className={styles.sideCard} aria-label="成员权限详情">
                    <div className={styles.sideHeader}>
                      <h2>{selectedMember ? `${selectedMember.name} · ${selectedMember.role_label}` : "成员详情"}</h2>
                      {selectedMember && (
                        <span
                          className={`${styles.statusPill} ${
                            selectedMember.status === "active" ? styles.statusActive : styles.statusDisabled
                          }`}
                        >
                          {selectedMember.status === "active" ? "授权生效" : "已停用"}
                        </span>
                      )}
                    </div>
                    {selectedMember ? (
                      <div className={styles.detailBody}>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>所属组织</span>
                          <span className={styles.metaValue}>
                            {membersQuery.data?.organization_name ?? "轻食零售组织"}
                          </span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>授权店铺</span>
                          <span className={styles.metaValue}>{selectedMember.scope_summary}</span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>角色能力</span>
                          <ul className={styles.bulletList}>
                            {selectedMember.capabilities.map(item => (
                              <li key={item}>{item}</li>
                            ))}
                          </ul>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>数据边界</span>
                          <span className={styles.metaValue}>{selectedMember.data_boundary}</span>
                        </div>
                        <div className={styles.metaRow}>
                          <span className={styles.metaLabel}>禁止动作</span>
                          <ul className={styles.bulletList}>
                            {selectedMember.forbidden_actions.map(item => (
                              <li key={item}>{item}</li>
                            ))}
                          </ul>
                        </div>
                        <div className={styles.sideActions}>
                          <Button type="primary" size="small" onClick={() => openEditModal(selectedMember)}>
                            调整授权 / 状态
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <div className={styles.detailBody}>暂无匹配成员记录。</div>
                    )}
                  </aside>

                  <section className={styles.sideCard}>
                    <div className={styles.sideHeader}>
                      <h2>权限说明</h2>
                    </div>
                    <div className={styles.detailBody}>
                      <div className={styles.noticeBox}>
                        未指定店铺的成员关系代表组织级权限；已指定店铺时仅在授权店铺内生效，并保留不可变审计记录。
                      </div>
                    </div>
                  </section>
                </div>
              </div>
            ),
          },
          {
            key: "shops",
            label: "组织与店铺",
            children: (
              <div className={styles.layoutGrid}>
                <section className={styles.panel}>
                  <div className={styles.toolbar}>
                    <strong>店铺列表（{shopsQuery.data?.organization_name ?? "当前组织"}）</strong>
                    <span className={styles.tableCount}>共 {shops.length} 家店铺</span>
                  </div>
                  <Table
                    className={styles.table}
                    rowKey="id"
                    columns={shopColumns}
                    dataSource={shops}
                    loading={shopsQuery.isLoading}
                    pagination={false}
                  />
                </section>

                <aside className={styles.sideStack}>
                  <section className={styles.sideCard} aria-label="组织详情">
                    <div className={styles.sideHeader}>
                      <h2>组织详情</h2>
                      <span className={`${styles.statusPill} ${styles.statusActive}`}>组织范围</span>
                    </div>
                    <div className={styles.detailBody}>
                      <div className={styles.metaRow}>
                        <span className={styles.metaLabel}>组织名称</span>
                        <span className={styles.metaValue}>{shopsQuery.data?.organization_name ?? "轻食零售组织"}</span>
                      </div>
                      <div className={styles.metaRow}>
                        <span className={styles.metaLabel}>组织编号</span>
                        <span className={styles.metaValue}>
                          {shopsQuery.data?.organization_code || `ORG-${String(shopsQuery.data?.organization_id ?? 1).padStart(3, "0")}`}
                        </span>
                      </div>
                      <div className={styles.metaRow}>
                        <span className={styles.metaLabel}>组织状态</span>
                        <span className={styles.metaValue}>
                          {shopsQuery.data?.organization_status === "disabled" ? "已停用" : "启用"}
                        </span>
                      </div>
                      <div className={styles.metaRow}>
                        <span className={styles.metaLabel}>店铺数</span>
                        <span className={styles.metaValue}>{shops.length} 个</span>
                      </div>
                      <div className={styles.metaRow}>
                        <span className={styles.metaLabel}>授权边界</span>
                        <span className={styles.metaValue}>店铺级成员仅访问指定店铺；组织管理员跨全组织。</span>
                      </div>
                    </div>
                  </section>
                </aside>
              </div>
            ),
          },
        ]}
      />

      <Modal
        title="新增组织成员"
        open={createOpen}
        destroyOnHidden
        onCancel={() => setCreateOpen(false)}
        onOk={() => {
          void handleCreateSubmit()
        }}
        confirmLoading={submitting}
        okText="确认创建"
        cancelText="取消"
      >
        <div className={styles.formGroup}>
          {actionError && <Alert type="error" showIcon message={actionError} />}
          <div className={styles.fieldRow}>
            <label htmlFor="create-username">登录账号</label>
            <Input
              id="create-username"
              placeholder="例如 ops.li"
              value={createUsername}
              onChange={event => setCreateUsername(event.target.value)}
            />
          </div>
          <div className={styles.fieldRow}>
            <label htmlFor="create-name">成员姓名</label>
            <Input
              id="create-name"
              placeholder="例如 李客服"
              value={createName}
              onChange={event => setCreateName(event.target.value)}
            />
          </div>
          <div className={styles.fieldRow}>
            <label htmlFor="create-password">初始密码（至少 8 位）</label>
            <Input.Password
              id="create-password"
              value={createPassword}
              onChange={event => setCreatePassword(event.target.value)}
            />
          </div>
          <div className={styles.fieldRow}>
            <label>固定角色</label>
            <Select
              className={styles.fullWidth}
              value={createRole}
              onChange={val => setCreateRole(val)}
              options={ROLE_OPTIONS}
            />
          </div>
          <div className={styles.fieldRow}>
            <label>数据权限范围</label>
            <Radio.Group
              value={createScopeType}
              onChange={event => setCreateScopeType(event.target.value)}
              options={[
                { value: "shops", label: "指定店铺" },
                { value: "org", label: "组织级（全部店铺）" },
              ]}
            />
          </div>
          {createScopeType === "shops" && (
            <div className={styles.fieldRow}>
              <label>授权店铺</label>
              <Select
                mode="multiple"
                className={styles.fullWidth}
                value={createShopIds}
                onChange={setCreateShopIds}
                options={shops.map(s => ({ value: s.id, label: s.name }))}
              />
            </div>
          )}
        </div>
      </Modal>

      <Modal
        title={editMember ? `调整成员授权 · ${editMember.name}` : "调整成员授权"}
        open={Boolean(editMember)}
        destroyOnHidden
        onCancel={() => setEditMember(null)}
        onOk={() => {
          void handleEditSubmit()
        }}
        confirmLoading={submitting}
        okText="保存变更"
        cancelText="取消"
      >
        <div className={styles.formGroup}>
          {actionError && <Alert type="error" showIcon message={actionError} />}
          <div className={styles.fieldRow}>
            <label>账号状态</label>
            <Radio.Group
              value={editStatus}
              onChange={event => setEditStatus(event.target.value)}
              options={[
                { value: "active", label: "启用" },
                { value: "disabled", label: "停用" },
              ]}
            />
          </div>
          <div className={styles.fieldRow}>
            <label>固定角色</label>
            <Select
              className={styles.fullWidth}
              value={editRole}
              onChange={val => setEditRole(val)}
              options={ROLE_OPTIONS}
            />
          </div>
          <div className={styles.fieldRow}>
            <label>数据权限范围</label>
            <Radio.Group
              value={editScopeType}
              onChange={event => setEditScopeType(event.target.value)}
              options={[
                { value: "shops", label: "指定店铺" },
                { value: "org", label: "组织级（全部店铺）" },
              ]}
            />
          </div>
          {editScopeType === "shops" && (
            <div className={styles.fieldRow}>
              <label>授权店铺</label>
              <Select
                mode="multiple"
                className={styles.fullWidth}
                value={editShopIds}
                onChange={setEditShopIds}
                options={shops.map(s => ({ value: s.id, label: s.name }))}
              />
            </div>
          )}
        </div>
      </Modal>
    </main>
  )
}
