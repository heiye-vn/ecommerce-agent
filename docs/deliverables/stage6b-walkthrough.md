# 阶段 6B 交付与验收报告：系统管理收官、动态时钟与故障注入、全链路 Trace 与容器化部署

> 执行范围：按 [stage6-implementation-plan.md](stage6-implementation-plan.md) 完成 **阶段 6B**（阶段 6 收官交付），涵盖 0011 数据库迁移、全链路 `trace_id` 追踪、跨进程动态业务时钟、持久化沙箱故障注入、`admin.demo` 组织管理员权限隔离、系统管理最后 3 个桌面端页面、侧栏沙箱状态卡以及 Docker Compose 一键全栈部署。

---

## 一、交付清单与核心工程能力

### 1. 数据模型与可回滚迁移（`0011_stage6_sandbox_trace`）
- **新增沙箱运行态与故障规则模型**：[sandbox.py](../../backend/app/models/sandbox.py)
  - `sandbox_runtime_state`：跨 API、Outbox Publisher、Consumer、Scheduler 进程共享的动态业务日期覆盖表（`env_key` 唯一约束、`business_date` 可空）。
  - `sandbox_fault_rules`：持久化故障注入规则表，支持 `worker_transient_error`、`worker_non_retryable_error`、`rerank_timeout` 三类场景，支持按 `shop_id` / `target_job_no` / `target_resource_type` 与命中次数 `remaining_hits` 精确控制。
- **全链路 Trace 字段扩展**：在 `agent_tasks`（[models/agent.py](../../backend/app/models/agent.py)）、`jobs` 与 `audit_logs`（[models/reliability.py](../../backend/app/models/reliability.py)）新增 `trace_id VARCHAR(64)` 与索引。
- **可回滚迁移**：[0011_stage6_observability_sandbox.py](../../backend/alembic/versions/0011_stage6_observability_sandbox.py) 完整实现 `upgrade()` 与 `downgrade()`，并通过 `test_database.py` 的 `alembic check` 零漂移校验。

### 2. 全链路 `trace_id` 追踪与跨进程动态业务时钟
- **请求级 Trace 上下文**：[telemetry.py](../../backend/app/core/telemetry.py) 与 [main.py](../../backend/app/main.py) HTTP 中间件读取或生成 `X-Trace-Id`（格式 `tr-<hex16>`），输出敏感字段脱敏的结构化 JSON 日志并回传 `X-Trace-Id` 响应头；预留 `OTEL_EXPORTER_OTLP_ENDPOINT` 与 `LANGSMITH_TRACING` 零侵入可选钩子。
- **跨进程透传链路**：`HTTP 请求 → AgentTask → Job → OutboxEvent.payload → Consumer (bind_trace_id) → AuditLog`，使异步重试、死信入队与业务执行审计全部关联到同一 `trace_id`。
- **跨进程动态业务时钟**：[clock.py](../../backend/app/core/clock.py) 新增异步 `resolve_business_date` 与 `resolve_now`；全部业务 API 路由与 `scheduler.py`、`jobs.py` 均从数据库实时读取业务日期，推进日期后 Scheduler 可现场触发已排期促销自动激活与结束。

### 3. 组织管理员、持久化故障注入与系统管理三大后端 API
- **管理员与统一全量种子**：[seed_stage6.py](../../backend/app/services/seed_stage6.py)、[scripts/seed_stage6.py](../../backend/scripts/seed_stage6.py)（幂等创建 `admin.demo` 组织级管理员与默认沙箱运行态），以及统一全量种子脚本 [seed_all.py](../../backend/scripts/seed_all.py)。
- **权限与环境双重门禁**：[api/auth.py](../../backend/app/api/auth.py) 新增 `OrgAdmin` 与 `SandboxAdmin` 依赖（校验 `Membership(shop_id=None, role=Role.ADMIN)` 与 `AppSettings.sandbox_mode`），`LoginResponse` 新增 `is_org_admin`、`sandbox_mode`、`business_date` 字段。
- **沙箱管理与故障注入**：[api/sandbox.py](../../backend/app/api/sandbox.py)、[services/sandbox.py](../../backend/app/services/sandbox.py)
  - 独立短事务原子扣减故障命中次数，避免因业务异常回滚导致规则无限触发；
  - [consumer.py](../../backend/app/workers/consumer.py) 接入 Worker 暂态故障（自动退避重试进 DLQ 并支持人工恢复）与不可恢复异常；
  - [services/knowledge.py](../../backend/app/services/knowledge.py) 接入 `_TimeoutFaultRerankClient`，触发 `rerank_timeout` 时安全降级至 RRF 原始排序（`rerank_degraded=true`）。
- **审计与调用记录 API**：[api/audit.py](../../backend/app/api/audit.py) 提供 `GET /api/shops/{shop_id}/audit-logs`（按店铺隔离、支持 `trace_id` / 事件 / 关键词 / 业务日期筛选）与 `GET /api/shops/{shop_id}/agent/traces`（展示任务耗时、工具调用链与错误摘要）。
- **用户与店铺权限 API**：[api/permissions.py](../../backend/app/api/permissions.py) 提供 `GET /api/org/members`、`GET /api/org/shops`、`POST /api/org/members`、`PATCH /api/org/members/{user_id}`，内置唯一活跃组织管理员保护（`409 LAST_ORG_ADMIN_PROTECTED`），所有变更写入 `AuditLog`。

### 4. 前端系统管理最后 3 页与侧栏沙箱状态卡
- **外壳与侧栏升级**：[App.tsx](../../frontend/src/App.tsx)、[App.module.css](../../frontend/src/App.module.css)、[router.tsx](../../frontend/src/router.tsx) 补齐 `/permissions`、`/audit`、`/sandbox`（按 `sandboxMode && isOrgAdmin` 条件渲染菜单项），侧栏左下角展示实时「本地业务沙箱」业务日期与店铺时区状态卡。
- **新增 3 个桌面端页面**：
  - [permissions](../../frontend/src/pages/permissions/index.tsx)：「成员权限」+「组织与店铺」双 Tab、右侧角色能力与数据边界详情卡、`destroyOnHidden` 新增/调整授权弹窗；
  - [audit](../../frontend/src/pages/audit/index.tsx)：「业务审计」+「工具与模型调用」双 Tab、按 `Trace ID` 一键串联、右侧变更前后 JSON Diff 与工具调用链摘要；
  - [sandbox](../../frontend/src/pages/sandbox/index.tsx)：管理员可执行测试数据初始化、业务日期推进/设定/重置（实时同步侧栏状态卡）与持久化故障模拟；非管理员访问精确呈现「无权访问沙箱管理」拒绝引导页且不请求受保护接口。

### 5. 容器化一键部署
- 新增 [backend/Dockerfile](../../backend/Dockerfile)、[frontend/Dockerfile](../../frontend/Dockerfile)、[frontend/nginx.conf](../../frontend/nginx.conf)（为 `/api/shops/*/agent/query/stream` 关闭 `proxy_buffering` 并透传 `X-Trace-Id`）、前后端 `.dockerignore`、更新 [docker-compose.yml](../../docker-compose.yml)（`full` profile 编排 `migrate` → `backend-api`、`worker-outbox`、`worker-consumer`、`worker-scheduler`、`frontend`）、[.env.example](../../.env.example) 与 [README.md](../../README.md)。

---

## 二、自动化与构建门禁实测结果

| 检查项 | 命令 | 实测结果 |
| --- | --- | --- |
| 后端代码规范 | `cd backend && uv run ruff check app tests scripts` | `All checks passed!`（0 错误） |
| 后端类型检查 | `cd backend && uv run mypy app scripts` | `Success: no issues found in 104 source files` |
| 后端全量测试 | `cd backend && uv run pytest -q` | **`72 passed`**（含 `test_database.py` 3 项 + `test_stage6b_system_management.py` 2 项 + 全部既有阶段 0–6A 用例） |
| 前端全量测试 | `cd frontend && npm test -- --run` | **12 个测试文件、45/45 用例全绿**（含新增 [stage6b_system_management.test.tsx](../../frontend/tests/stage6b_system_management.test.tsx) 3 项） |
| 前端生产构建 | `cd frontend && npm run build` | `tsc && vite build` 成功 |
| 全栈 Docker 编排 | `docker compose --profile full config -q && docker compose --profile full build` | **6/6 镜像构建成功**（`migrate`、`backend-api`、`worker-outbox`、`worker-consumer`、`worker-scheduler`、`frontend`） |

---

## 三、桌面端三视口浏览器实测结果

在本地数据库升级 `0011` 并初始化 `admin.demo` 后，于 `http://localhost:5173` 实测管理员（`admin.demo`）与非管理员（`ops.demo`）两套账号：

1. **管理员（`admin.demo`）功能与交互实测**：
   - 登录跳转 `/` 后，侧栏「系统管理」显示全部 6 项，左下角「本地业务沙箱」显示 `2026-11-21` / `Asia/Shanghai`，`/` 在 `1440×900` 下无全局滚动条；
   - `/permissions`：正确加载 `ops.demo`、`approver.demo`、`admin.demo`，点击行更新右侧角色边界卡片，「组织与店铺」Tab 展示 2 家店铺统计；
   - `/audit`：「业务审计」Tab 展示 4 条不可变审计与变更前后 JSON Diff；「工具与模型调用」Tab 展示 10 条历史调用与右侧 `get_inventory_turnover` 等工具耗时链路（无模型切换控件）；
   - `/sandbox`：点击「推进 1 天」后业务日期与侧栏状态卡同步更新为 `2026-11-22`，点击「重置基准日」后同步恢复为 `2026-11-21`，「最近操作」表记录 2 条操作轨迹。
2. **三视口尺寸校验**：
   - `1440×900`：`/permissions`、`/audit`、`/sandbox` 均无横向滚动条（`1440px` 契合视口宽度），随多行表格/最近操作卡片内容纵向自然延展无截断错位；
   - `1920×1080`：`/permissions` 与 `/sandbox` 一屏无全局纵横向滚动条，`/audit` 10 行调用记录下纵向自然滚动、无横向溢出；
   - `2560×1440`：全部 3 个页面均在一屏内完整呈现，零横向/纵向全局滚动条。
3. **非管理员（`ops.demo`）权限隔离实测**：
   - 登录后侧栏不展示「沙箱管理」入口；
   - 直接访问 `http://localhost:5173/sandbox` 呈现「无权访问沙箱管理 / 没有沙箱管理权限」拒绝引导页，且控制台无未捕获 JS 运行期错误，未向 `/api/sandbox/status` 发起请求。
