# Stage 9：原型全缺口补齐（Prototype Parity Closure）实施计划

## 1. 背景与目标

对照 `prototypes/png/` 中的 68 张业务原型图与当前全栈系统的对照审计结果，Stage 9 一次性补齐全部功能级、交互联动级与筛选/口径级缺口，同时严格遵守桌面端定位（`1440x900`、`1920x1080`、`2560x1440`）、`DESIGN.md` 视觉规范及模块化单体服务边界。

## 2. 缺口补齐与架构设计

### 2.1 数据库与模型层（Alembic `0013_stage9_prototype_parity`）

- `backend/app/models/catalog.py`：`Sku` 新增可空规格字段 `spec`（`String(120)`）。
- `backend/app/models/promotion.py`：促销状态约束 `ck_promotions_status` 增加 `'draft'`。
- `backend/app/models/reliability.py`：通知类别约束 `ck_notifications_category` 增加 `'inventory'`。
- `backend/alembic/versions/0013_stage9_prototype_parity.py`：以上结构与约束的向前/向后迁移（`down_revision = "0012_langgraph_checkpoints"`）。

### 2.2 后端 Schema、Service 与 API

1. **商品详情与资料维护（`backend/app/schemas/catalog.py`、`services/catalog.py`、`api/catalog.py`）**
   - 扩展 `CatalogSku` 返回 `sku_id`、`product_id`、`spu_code`、`spec`、`cost`。
   - 新增 `GET /api/shops/{shop_id}/catalog/{sku_id}`（返回 `CatalogSkuDetail`：单品详情、7 日销量、资料检查项 `checks`、关联活动 `promotions`）。
   - 新增 `PATCH /api/shops/{shop_id}/catalog/{sku_id}`（仅允许 `OperatorShop` 更新 `product_name`、`category`、`spec`、`status`，`CatalogSkuUpdateRequest` 使用 `extra="forbid"` 禁止越权改价改库存，写入 `catalog.updated` 不可变审计日志）。
2. **全站聚合快捷搜索（`backend/app/schemas/search.py`、`services/search.py`、`api/search.py`、`main.py`）**
   - 新增 `GET /api/shops/{shop_id}/search?q=...`，按单店边界聚合检索商品 SKU、订单、促销活动、审批单与后台任务。
3. **促销草案保存、提交与实时预检（`backend/app/schemas/promotions.py`、`services/promotions.py`、`api/promotions.py`）**
   - 新增 `POST /api/shops/{shop_id}/promotions/preview-check`：后端权威测算促销价、库存门槛、时段冲突及低于成本风险提示。
   - 新增 `POST /api/shops/{shop_id}/promotions/draft`（保存 `'draft'` 状态草案）与 `POST /api/shops/{shop_id}/promotions/{promotion_id}/submit`（草案提交审批），支持草案撤回作废。
4. **低库存通知与流水时间筛选（`backend/app/schemas/notifications.py`、`services/inventory.py`、`api/inventory.py`、`services/seed_stage4.py`）**
   - `GET /api/shops/{shop_id}/inventory/movements` 新增 `days` 筛选参数。
   - `apply_inventory_movement` 在售 SKU 可售库存跌破预警线时自动写入 `category="inventory"` 通知；`seed_stage4` 幂等补齐 `SKU-005` 低库存演示通知。
5. **订单售后状态与事件时间线（`backend/app/schemas/orders.py`、`services/orders.py`）**
   - `OrderSummary` 新增 `aftersales_status`；`OrderDetail` 新增 `events: list[OrderEventItem]` 时间线。
6. **任务阶段、工具调用、状态差异与人工处理意见（`backend/app/schemas/jobs.py`、`services/jobs.py`、`api/jobs.py`）**
   - `JobSummary` 新增 `current_stage`；`JobDetail` 新增 `trace_id`、`tool_calls`、`state_diff`、`manual_notes`。
   - 新增 `POST /api/shops/{shop_id}/jobs/{job_id}/notes` 记录死信/失败任务人工排查意见。
7. **审计与平铺单次调用详情（`backend/app/schemas/audit.py`、`services/audit.py`、`api/audit.py`）**
   - 新增 `GET /api/shops/{shop_id}/agent/calls` 与 `GET /api/shops/{shop_id}/agent/calls/{call_id}`，返回平铺模型/工具单次调用列表及 `FlatCallDetailResponse`（含 `impact_steps` 与 `advice`）。
8. **权限编码审计反馈、库存周转日均库存与初始角标（`schemas/permissions.py`、`services/permissions.py`、`schemas/analytics.py`、`services/analytics.py`、`schemas/auth.py`、`services/auth.py`）**
   - 组织/店铺列表补充 `organization_code`、`organization_status`、`shop_code`；成员授权变更返回 `last_audit_id`、`last_change_before`、`last_change_after`。
   - 库存周转补充 `avg_daily_available_qty` 与 `total_avg_daily_available_qty`。
   - `ShopAccess` 新增 `unread_notifications` 与 `pending_approvals`，随登录/刷新会话一次性下发。

### 2.3 前端页面与交互闭环

- **全局外壳与搜索（`App.tsx`、`GlobalSearchModal.tsx`、`router.tsx`）**：新增顶栏 `CA` 标志与 `⌘K` 全局搜索触发按钮、店铺切换提示底栏、头像与角色副标、侧栏审批待办角标；新增 `/catalog/:skuId`、`/catalog/:skuId/edit`、`/promotions/new`、`/audit/calls/:callId` 路由。
- **商品运营（`pages/catalog/index.tsx`）**：列表增加「查看库存预警」按钮与行级「查看详情 / 查看库存」联动；新增商品详情页与编辑资料页；库存流水增加时间范围筛选。
- **促销管理（`pages/promotions/index.tsx`）**：列表增加「活动时段」日期筛选；「新建促销草案」跳转 `/promotions/new` 双栏配置页并接入实时规则校验、保存草案及草案送审/作废。
- **Agent 对话（`pages/agent/index.tsx`）**：三类待确认方案卡均补充「修改方案」「取消方案」按钮；跨店会话警告新增一键「切回 {原店铺名}」按钮。
- **订单售后与经营分析（`pages/orders/index.tsx`、`pages/analytics/index.tsx`）**：订单增加 4 格统计条、「售后状态」筛选、异常搜索/7 天过滤、退款申请日期过滤及详情「事件」时间线；经营日报增加 `日报日期` 与「用 Agent 查数」，库存周转补充「日均可售库存」列与「用 Agent 查数」。
- **任务、权限、通知、沙箱与审计（`pages/tasks/index.tsx`、`pages/permissions/index.tsx`、`pages/notifications/index.tsx`、`pages/sandbox/index.tsx`、`pages/audit/index.tsx`）**：补齐任务「当前阶段」列/分页/工具调用/状态差异/死信处理意见弹窗、成员变更前后对比 Banner 与组织/店铺编码详情卡、低库存 `inventory` 通知跳转库存、沙箱「查看预置样例」弹窗，以及审计「业务日期」筛选、结果/详情跳转列、任务聚合与「平铺单次调用」视图切换及 `/audit/calls/:callId` 调用详情页。

## 3. 验收标准

1. 后端迁移 `alembic upgrade head && alembic check` 零待迁移差异，`ruff`、`mypy`、`pytest -q` 全量 0 错通过。
2. 前端 `npm test -- --run` 与 `tsc && vite build` 全量 0 错通过，兼容 Stage 1-8 既有测试契约。
3. 真实桌面浏览器按 `1440x900`、`1920x1080`、`2560x1440` 三视口验证无横向溢出、无意外全局滚动条及零业务报错。
