# Stage 9：原型全缺口补齐验证报告（Walkthrough）

## 1. 变更交付清单

### 1.1 后端改动
- **迁移与 ORM**：[0013_stage9_prototype_parity.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/alembic/versions/0013_stage9_prototype_parity.py)、[catalog.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/models/catalog.py)、[promotion.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/models/promotion.py)、[reliability.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/models/reliability.py)
- **接口、服务与契约**：[catalog.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/catalog.py)、[search.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/search.py)、[promotions.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/promotions.py)、[inventory.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/inventory.py)、[jobs.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/jobs.py)、[audit.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/api/audit.py)，以及对应 `schemas/`、`services/` 与 [auth.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/services/auth.py)、[analytics.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/services/analytics.py)、[orders.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/services/orders.py)、[permissions.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/services/permissions.py)、[seed_stage4.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/app/services/seed_stage4.py)
- **自动化测试**：新增 [test_stage9_prototype_parity.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/tests/integration/test_stage9_prototype_parity.py)，同步扩展 [test_auth.py](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/backend/tests/integration/test_auth.py) 中 `CatalogSku` 新字段严格字典校验。

### 1.2 前端改动
- **外壳、路由与查询层**：[queries.ts](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/api/queries.ts)、[auth.ts](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/auth.ts)、[App.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/App.tsx)、[GlobalSearchModal.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/components/GlobalSearchModal.tsx)、[router.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/router.tsx)
- **业务与治理页面**：[catalog/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/catalog/index.tsx)、[promotions/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/promotions/index.tsx)、[agent/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/agent/index.tsx)、[orders/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/orders/index.tsx)、[analytics/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/analytics/index.tsx)、[approvals/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/approvals/index.tsx)、[tasks/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/tasks/index.tsx)、[permissions/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/permissions/index.tsx)、[notifications/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/notifications/index.tsx)、[sandbox/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/sandbox/index.tsx)、[audit/index.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/src/pages/audit/index.tsx)
- **自动化测试**：新增 [stage9_prototype_parity.test.tsx](file:///Users/shunpingzi/Desktop/AI-Agent/ecommerce-agent/frontend/tests/stage9_prototype_parity.test.tsx)。

## 2. 自动化门禁实测结果

| 门禁项 | 执行命令 | 实测结果 |
|---|---|---|
| 后端数据库迁移检查 | `cd backend && uv run alembic check` | `No new upgrade operations detected.`（exit 0） |
| 后端代码规范检查 | `cd backend && uv run ruff check app tests scripts` | `All checks passed!`（exit 0） |
| 后端静态类型检查 | `cd backend && uv run mypy app scripts` | `Success: no issues found in 124 source files`（exit 0） |
| 后端全量测试 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q` | `87 passed, 17 warnings in 96.52s`（0 failed / 0 skipped） |
| 前端全量测试 | `cd frontend && npm test -- --run` | `Test Files 18 passed (18)`, `Tests 59 passed (59)`（exit 0） |
| 前端生产构建与 TS 检查 | `cd frontend && npm run build` | `tsc && vite build` `✓ 3662 modules transformed. ✓ built in 432ms`（exit 0） |

## 3. 本地端到端与三视口浏览器验收

- **访问来源**：`http://127.0.0.1:7630`（由宿主 `BROWSER_HOST_FACTS` 核实 `visited_origins: http://127.0.0.1:7630`，`blocked_origins: none`），本地后端 `uvicorn` 运行于 `http://127.0.0.1:7620`。
- **全链路实测确认项**：
  1. 顶栏展示 `CA` 徽标、`⌘K` 全局快捷搜索弹窗与通知未读角标，检索 `SKU-001` 并跳转 `/catalog/1`。
  2. `/catalog/1` 展示 4 格指标、资料检查与关联活动，点击「编辑商品资料」进入 `/catalog/1/edit` 可保存更新并返回（验收后已复原演示商品名）；`/catalog` 列表「查看库存预警」可切换至库存与流水视图。
  3. `/promotions` 点击「新建促销草案」进入 `/promotions/new` 双栏表单与实时规则校验卡片，正确回显后端核算活动价。
  4. `/orders` 顶部 4 格统计条与「售后状态」筛选正常；订单详情 `/orders/27` 展示「事件」时间线卡片。
  5. `/analytics` 经营日报呈现「日报日期」选择器与「用 Agent 查数」按钮；「库存周转与异常」表格展示「日均可售库存」列。
  6. `/tasks` 展示「当前阶段」列及详情视图；`/permissions`「组织与店铺」呈现 `ORG-001` 与 `SHOP-001`/`SHOP-002`；`/audit` 支持按业务日期筛选及切换「平铺单次调用」进入 `/audit/calls/tool-50` 详情页；`/sandbox`「查看预置样例」弹窗正常展示。
- **三视口桌面布局与控制台检查**：
  - `1440x900`、`1920x1080`、`2560x1440` 下对 `/`、`/catalog/1`、`/promotions/new`、`/orders`、`/analytics`、`/audit` 抽检页面均保持零横向溢出；单屏主工作台 `/` 高度与视口齐平，无意外全局纵向滚动条（其中 `/audit` 在 `1440x900` 下因列较多，操作列位于表格局部滚动区域内，页面整体不溢出）。
  - 实测期间 HTTP `>= 500` 响应 `0` 个，console error `0` 条。
  - 最新核验截图已确认符合 `DESIGN.md`（奶油白 `#fbfbf5` 画布、主黑胶囊导航选中态、芦荟/开心果绿点缀、细线边框 `#e4e4e7`）。
