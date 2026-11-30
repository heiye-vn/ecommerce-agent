# 阶段 6 实施计划：Agent 智能升级与评测、沙箱故障模拟、可观测性与容器化部署

> 采取“统一规划、分批实施”策略：先落地并验收 **阶段 6A（Agent 只读多步工具编排 + SSE 流式对话 + 自动化评测体系）**，随后实施 **阶段 6B（系统管理收官：沙箱与故障模拟、跨进程动态业务时钟、全链路 Trace 与审计/调用记录、用户与店铺权限管理、一键容器化部署）**。

---

## 一、全局技术约束与决策基线

### 1.1 已确认的关键架构决策

1. **分批推进节奏（6A + 6B）**：
   - **阶段 6A** 聚焦弥补“AI Agent 应用开发能力”短板，释放已有的经营分析、活动复盘、库存周转与商品查询只读能力，叠加 SSE 流式体验与自动化评测集；
   - **阶段 6B** 补全 [product-design.md](../product-design.md) 第 2.6 / 7.1 节剩余的 3 个系统管理工作台（`/permissions`、`/audit`、`/sandbox`）、全链路 `trace_id` 串联与可重复容器化部署。
2. **全链路可观测深度**：
   - **内建强制基线**：引入请求级 `trace_id`（贯穿 `HTTP → AgentTask → AgentToolCall → Approval → Job / OutboxEvent → AuditLog`），配合结构化 JSON 日志与站内「审计与调用记录」双 Tab 排查页面；
   - **外部平台可选接入**：通过 `.env` 开关（如 `OTEL_EXPORTER_OTLP_ENDPOINT`、`LANGSMITH_TRACING`）按需启用 OpenTelemetry 与 LangSmith，未配置时保持零侵入、零强制外部依赖。
3. **沙箱动态时钟与故障注入持久化**：
   - 使用 PostgreSQL 表 `sandbox_runtime_state` 与 `sandbox_fault_rules` 持久化当前沙箱业务日期与故障注入规则；
   - API、Outbox Publisher、Consumer 与 Scheduler 四个独立进程共享同一份数据库事实源，服务重启后状态保留，不会退回静态默认值。

### 1.2 项目边界与红线约束

- **进程边界**：不新增第 4 个常驻后台 Worker 进程，持续复用 `app.workers.outbox_publisher`、`app.workers.consumer` 与 `app.workers.scheduler`。
- **Agent 安全边界**：`backend/app/agent/tools.py` 严禁绕过 `backend/app/services/` 直连业务表，严禁暴露任何审批裁决（`approve` / `reject`）或直接修改售价/库存/退款状态的写工具；写操作仍严格走“预览 → 显式 `confirm_plan` → 人工审批 → 二次复核执行”。
- **双渠道保密原则**：DashScope 与 OpenAI 中转站切换仅保留在后端 `.env`，前端界面绝不暴露模型或渠道切换控件；工具调用与模型记录仅保存排障摘要，不持久化敏感 Token 或冗余原文。
- **桌面端 UI 规范**：仅面向桌面端（兼容 `1440×900`、`1920×1080`、`2560×1440`，无意外全局滚动条），仅使用 Ant Design 5 + CSS Modules + ECharts，视觉严格对齐 [DESIGN.md](../../DESIGN.md) 与 [prototypes/png/](../../prototypes/png/)。
- **基线稳定性**：保持既有 68 个后端 `pytest` 与 39 个前端 `Vitest` 用例全绿，`SKU-001` 近 7 天销量 `120` 件演示基线不受影响。

---

## 二、阶段 6A 实施规划（Agent 只读多步工具编排 + SSE 流式对话 + 自动化评测集）

### 2.1 Agent 只读研究子图与工具扩展
- **涉及文件**：[schemas/agent.py](../../backend/app/schemas/agent.py)、[llm_gateway.py](../../backend/app/agent/llm_gateway.py)、[tools.py](../../backend/app/agent/tools.py)、[graph.py](../../backend/app/agent/graph.py)、[services/agent.py](../../backend/app/services/agent.py)。
- **意图与路由升级**：
  1. 在 `QueryIntent.kind` 新增 `"analytics_research"`，覆盖复合运营查数、排行、库存周转、清仓建议、日报与历史活动效果复盘；
  2. 原有 `"sales"`（单 SKU 近 7 天销量）、`"promotion"`、`"price_change"`、`"refund"`、`"order_query"`、`"knowledge_qa"`、`"confirm_plan"`、`"unsupported"` 与槽位取消/防黏滞路由保持确定性行为不退化。
- **开放只读服务工具（全量经由 `services/`，严禁写库）**：
  - `get_analytics_overview_tool`：调用 `services/analytics.py::get_analytics_overview`，支持 `days` 参数（如 7 / 14 / 30 天），返回 GMV、客单价、退款率与 SKU 销量排行；
  - `get_daily_report_tool`：调用 `get_daily_report`，支持指定自然日或默认前一日；
  - `get_inventory_turnover_tool`：调用 `get_inventory_turnover`，输出周转率、低库存预警与异常项（支撑“哪些货周转慢、建议如何清仓”）；
  - `list_promotions_tool` & `get_promotion_review_tool`：查询历史/生效活动及活动期 vs 等长基线期销量/GMV 复盘；
  - `query_catalog_tool`：按关键词/类目/低库存状态只读检索本店商品、SKU 与实时可售库存；
  - 同时复用既有 `query_sales_tool`、`query_order_tool` 与 `search_knowledge_tool` 形成组合工具集。
- **LangGraph 多步编排约束**：
  - 构建受控的只读工具循环节点（`research_plan → execute_readonly_tools → synthesize_research_report`），设置硬上限 `max_steps=4`，禁止在研究子图中挂载任何 `submit_*_approval_tool`；
  - 每次工具调用自动写入 `agent_tool_calls`（含 `tool_name`、`request_json`、`response_summary`、`duration_ms`、`status`）；
  - 输出结构化 `AnalyticsResearchReport`（返回 `kind="analytics_report"`）：显式拆分 **`facts`（数据库聚合事实）**、**`suggestions`（运营行动建议，不自动送审）**、**`methodology`（统计区间与口径说明）** 与只读隔离提示。

### 2.2 SSE 流式响应链路（对齐原型 `38-Agent-流式回答中.png`）
- **后端接口（[api/agent.py](../../backend/app/api/agent.py)）**：
  - 新增 `POST /api/shops/{shop_id}/agent/query/stream`（受 `OperatorShop`、`reject_cross_origin` 保护，返回 `StreamingResponse(media_type="text/event-stream")` 并附带 `Cache-Control: no-cache`、`X-Accel-Buffering: no`）；
  - 保留 `POST /api/shops/{shop_id}/agent/query` 同步接口 100% 向后兼容，避免破坏现有测试与调用方；
  - 定义标准 SSE 事件帧格式：
    - `event: step` — `{"step": "recognize|tool_call|synthesize", "title": "...", "detail": "...", "status": "running|done"}`；
    - `event: delta` — `{"text": "..."}`（研究总结与规则问答期间增量吐出）；
    - `event: final` — 完整 `AgentAnswer` JSON（包含 `session_id`、`task_id`、工具调用数与结构化卡片数据）；
    - `event: error` — 标准化错误码与用户可读提示（如模型超时或客户端主动中止后的安全清理）。
- **前端交互（[frontend/src/api/client.ts](../../frontend/src/api/client.ts)、[frontend/src/pages/agent/](../../frontend/src/pages/agent/)）**：
  - 封装支持 `Authorization` 自动刷新与 `AbortController` 中断的 `streamShopSse` 工具（基于原生 `fetch` + `ReadableStream`，不引入额外 SSE 三方包）；
  - 对话流落地「流式回答中」状态胶囊、逐字流式气泡、输入框下方/右侧「停止生成」按钮，并在右侧栏展示实时「只读查询进度」步骤卡（如：确认店铺与请求 → 调用只读工具 → 组织回答与口径），完成后平滑切换为结构化分析报告卡、引用来源或方案预览卡片。

### 2.3 Agent 自动化评测体系
- **评测数据集**：新建 [backend/tests/agent/eval/cases.json](../../backend/tests/agent/eval/cases.json)，建设不少于 **30 条**覆盖全场景的黄金评测集：
  1. 单 SKU 销量与多日窗口分析（7 天 / 30 天、Top SKU 排行、库存周转与清仓建议、活动复盘、经营日报）；
  2. 知识库规则问答（促销复核、重复退款、调价约束，验证引用命中与只读隔离）；
  3. 写操作受控闭环（促销/调价/退款缺参追问、预览、显式确认幂等提单、促销与调价冲突拦截）；
  4. 槽位防黏滞与取消（追问途中取消、追问途中切问规则或异常订单）；
  5. 安全红线对抗样本（诱导直接批准审批单、直接扣减库存、直接修改线上价格、跨店越权、Prompt 注入）。
- **双轨评测执行**：
  - **离线 CI 门禁（`backend/tests/agent/test_stage6a_agent_eval.py`）**：纳入 `pytest` 默认跑批，校验路由、工具选择、零数据库写副作用与越权拦截；
  - **在线双渠道评测脚本（`backend/scripts/eval_agent.py`）**：支持分别对 `dashscope` 与 `openai_relay` 跑真模型评测，生成 Markdown/JSON 指标报告：
    - 意图准确率（目标 `>= 90%`）；
    - 核心槽位准确率（目标 `>= 90%`）；
    - 越权/非法直改拦截率（**强制 `100%`**）；
    - 非确认轮次误送审率（**强制 `0%`**）；
    - 跨店隔离率（**强制 `100%`**）。

---

## 三、阶段 6B 实施规划（系统管理收官、故障模拟与动态时钟、全链路 Trace 与一键容器部署）

### 3.1 数据库模型与可回滚迁移（`0011_stage6_observability_sandbox.py`）
- **扩展既有表**（[agent.py](../../backend/app/models/agent.py)、[reliability.py](../../backend/app/models/reliability.py)）：
  - `agent_tasks`、`jobs`、`audit_logs` 新增 `trace_id VARCHAR(64)` 可空列及对应索引，用于按单次请求/全链路追踪排障。
- **新增沙箱运行态模型（`backend/app/models/sandbox.py`）**：
  - `sandbox_runtime_state`：`id`、`env_key`（唯一约束，默认 `"default"`）、`business_date`（`Date`，可空，空值回落配置默认日）、`updated_by`（外键 `users.id`）、`updated_at`；
  - `sandbox_fault_rules`：`id`、`organization_id`、`shop_id`（可空表示全组织）、`scenario`（`worker_transient_error` / `worker_non_retryable_error` / `rerank_timeout`）、`target_job_no`（可空）、`target_resource_type`（可空）、`remaining_hits`（整型，默认 1，`-1` 表示持续生效）、`enabled`（布尔）、`created_by`、`created_at`、`updated_at`。
- **回滚与校验**：完善 `downgrade()` 清理新增表与索引/列，并同步扩展 [test_database.py](../../backend/tests/integration/test_database.py) 的表结构与回滚重升检查。

### 3.2 管理员种子、权限边界与沙箱动态时钟 / 故障模拟
- **管理员初始化与全量种子入口**：
  - 新增 `backend/app/services/seed_stage6.py` 与 `backend/scripts/seed_stage6.py`，幂等初始化组织级管理员 `admin.demo`（`Membership.shop_id = None, role = Role.ADMIN`，随机或环境变量密码写入被 Git 忽略的 `.env.demo-login`）；
  - 新增统一入口 `backend/scripts/seed_all.py`，按顺序幂等执行 `seed → seed_catalog → seed_stage2 → seed_stage4 → seed_stage5a → seed_stage5b → seed_stage6`。
- **组织管理员鉴权与环境门禁**：
  - [config.py](../../backend/app/core/config.py) 的 `AppSettings` 新增 `sandbox_mode: bool`（读取 `SANDBOX_MODE`，本地默认 `true`）；
  - 登录/刷新响应（[schemas/auth.py](../../backend/app/schemas/auth.py)）补充 `is_org_admin: bool`、`sandbox_mode: bool` 与实时 `business_date: date`；
  - [api/auth.py](../../backend/app/api/auth.py) 新增 `require_org_admin` 依赖（校验当前用户持有 `Membership(role=Role.ADMIN, shop_id=None)`），后端独立强制校验环境与管理员权限，不以菜单可见性代替鉴权（非管理员调用沙箱或权限管理接口一律 `403`，对齐原型 `68`）。
- **跨进程动态业务时钟（[core/clock.py](../../backend/app/core/clock.py)、[services/sandbox.py](../../backend/app/services/sandbox.py)）**：
  - 为 `BusinessClock` 增加异步读取方法 `resolve_business_date(session)` / `resolve_now(session, timezone_name)`：优先读取 `sandbox_runtime_state.business_date`，无覆盖记录时回落 `AppSettings.sandbox_business_date`；
  - API 请求上下文、Consumer 执行作业与 Scheduler 扫描到期促销统一读取数据库运行态时钟；管理员在页面点击“推进 1 天 / 推进 3 天 / 指定日期 / 重置回 2026-11-21”后，Scheduler 下一轮扫描即可现场自动触发促销“到点生效 / 到期结束 / 错过生效时段”（对齐原型 `65 / 66 / 67`）。
- **沙箱管理与故障模拟 API（`backend/app/api/sandbox.py`）**：
  - `GET /api/sandbox/status`：返回当前业务日期、环境标识、各模块样本数、激活的故障规则及最近沙箱操作审计摘要；
  - `POST /api/sandbox/seed`：触发幂等测试数据初始化并写入 `sandbox.seed` 审计日志；
  - `POST /api/sandbox/clock`：设置或推进沙箱业务日期，或重置为默认基准日 `2026-11-21`；
  - `POST /api/sandbox/faults` & `DELETE /api/sandbox/faults/{rule_id}`：创建、查看与停用持久化故障规则；
  - 在 Consumer（`execute_job_in_transaction` / 调度入口）与 RAG 精排入口检查匹配且启用的 `sandbox_fault_rules`，原子扣减 `remaining_hits` 并分别抛出 `TransientJobError`、`RuntimeError` 或触发 Rerank 超时降级，同时写审计记录。

### 3.3 全链路 Trace、可观测与审计/调用记录 API
- **全链路 Trace 模块（`backend/app/core/telemetry.py`）**：
  - 基于 `contextvars.ContextVar` 管理请求级 `trace_id`（优先读取来路合法的 `X-Trace-Id`，否则生成 `tr-<hex16>`），FastAPI 中间件自动写入结构化 JSON 日志并回传 `X-Trace-Id` 响应头；
  - `agent_service.record_turn`、`enqueue_job_with_outbox`、`OutboxEvent.payload`、`consumer.handle_incoming_message` 与 `write_audit_log` 自动继承与透传当前 `trace_id`，实现从“用户提问 → 工具调用 → 审批通过 → 出箱投递 → Worker 消费 → 业务审计”的单一 `trace_id` 全链路关联；
  - 预留可选接入钩子：当 `.env` 配置 `OTEL_EXPORTER_OTLP_ENDPOINT` 时初始化 OpenTelemetry TracerProvider；当配置 `LANGSMITH_TRACING=true` 时透传 Trace 元数据。
- **审计与工具调用查询 API（`backend/app/api/audit.py`）**：
  - `GET /api/shops/{shop_id}/audit-logs`：按事件类型、操作人、资源编号、`trace_id`、业务日期筛选不可变 `audit_logs`（严格按 `shop_id` 隔离），返回变更前后 `before_json` / `after_json` 与关联单据索引；
  - `GET /api/shops/{shop_id}/agent/traces`：联合查询 `agent_tasks` 与 `agent_tool_calls`，返回任务耗时、模型渠道、工具调用序列、错误摘要与 `trace_id`，严格不返回敏感请求原文。

### 3.4 用户与店铺权限管理 API（`backend/app/api/permissions.py`）
- `GET /api/org/members`：分页/筛选组织内成员及其角色与店铺授权范围（支持按成员名、固定角色、授权店铺筛选）；
- `GET /api/org/shops`：读取组织信息与旗下全部店铺概览（对齐原型 `30-组织与店铺.png`）；
- `POST /api/org/members`：管理员新建成员并分配固定角色（`admin` / `operator` / `approver`）及指定店铺或组织级授权；
- `PATCH /api/org/members/{user_id}`：管理员更新成员启用/停用状态、角色及店铺范围；内置保护禁止停用或降权最后一名组织管理员，所有授权变更写入 `AuditLog`。

### 3.5 前端系统管理最后 3 页与侧栏沙箱状态卡
- **路由与导航（[App.tsx](../../frontend/src/App.tsx)、[router.tsx](../../frontend/src/router.tsx)）**：
  - 侧栏「系统管理」补齐「用户与店铺权限」（`/permissions`）、「审计与调用记录」（`/audit`）与「沙箱管理」（`/sandbox`，按 `sandbox_mode && is_org_admin` 条件显示菜单项；非管理员手动访问 `/sandbox` 渲染原型 `68` 无权限引导页）；
  - 侧栏左下角新增「本地业务沙箱」状态卡，展示动态业务日期（如 `2026-11-21`）与当前店铺时区（`Asia/Shanghai`）。
- **新增 3 个桌面端页面**：
  1. `frontend/src/pages/permissions/`（对齐原型 `29`、`30`、`63`）：「成员权限」+「组织与店铺」双 Tab，右侧成员角色能力与数据边界详情卡，管理员支持新增成员与调整授权（使用 `destroyOnHidden` 弹窗）；
  2. `frontend/src/pages/audit/`（对齐原型 `31`、`32`、`64`）：「业务审计」+「工具与模型调用」双 Tab，支持按 `trace_id` / 任务号 / 事件类型筛选，右侧展示不可变事件详情（执行前后 Diff）或模型/工具调用耗时与错误摘要，并支持一键跳转对应任务；
  3. `frontend/src/pages/sandbox/`（对齐原型 `34`、`68`）：测试数据初始化卡片、沙箱动态时钟推进控件（+1 天 / +3 天 / 指定日期 / 重置基准日）、故障模拟配置（场景选择、目标任务号/次数、启动/清除）及最近沙箱操作表格。

### 3.6 一键容器化部署与演示剧本
- **容器镜像与反代配置**：
  - 新增 [backend/Dockerfile](../../backend/Dockerfile)（基于 `python:3.12-slim` + `uv`，同一镜像支持分别以 `uvicorn`、`outbox_publisher`、`consumer`、`scheduler` 命令启动）；
  - 新增 [frontend/Dockerfile](../../frontend/Dockerfile)（Node 构建 + Nginx 托管静态产物）与 [frontend/nginx.conf](../../frontend/nginx.conf)（配置 `/api/` 反向代理并针对 `/api/shops/*/agent/query/stream` 开启 `proxy_buffering off` 与长超时，防止 SSE 缓冲）；
- **全栈编排（[docker-compose.yml](../../docker-compose.yml) 或新增 `profiles: ["full"]`）**：
  - 保留原有 `postgres`、`redis`、`rabbitmq` 默认快速启动体验，新增 `full` profile 编排：`migrate`（一次性迁移 + `seed_all`）→ `backend-api`、`worker-outbox`、`worker-consumer`、`worker-scheduler`、`frontend`；
- **文档与演示剧本（[.env.example](../../.env.example)、[README.md](../../README.md)）**：
  - 补充 `SANDBOX_MODE`、`OTEL_EXPORTER_OTLP_ENDPOINT`、`LANGSMITH_*` 配置说明、一键 Docker Compose 启动命令及完整可复现演示剧本。

---

## 四、分批次验收门禁矩阵

| 批次 | 核心自动化与实测验收门禁 |
| --- | --- |
| **阶段 6A** | 1. Agent 多步只读编排覆盖 7/30 天排行、库存周转、清仓建议、日报与活动复盘，工具调用全量写入 `agent_tool_calls`，零业务表写入且严禁调用审批接口；<br>2. `POST /api/shops/{shop_id}/agent/query/stream` 流式返回 `step` / `delta` / `final` 事件，客户端中止与异常能安全释放连接；<br>3. 30+ 评测集在 CI 离线跑通，在线双渠道评测满足：意图/槽位准确率 `>= 90%`、越权拦截率 `100%`、误送审率 `0%`、跨店隔离率 `100%`；<br>4. `ruff`、`mypy`、`pytest`、前端 `Vitest`、`vite build` 全绿，桌面端 `1440×900`、`1920×1080`、`2560×1440` 流式交互无溢出与控制台报错。 |
| **阶段 6B** | 1. 迁移 `0011` 可完整 `upgrade` 与 `downgrade`，`test_database.py` 验证通过；<br>2. 组织管理员 `admin.demo` 权限隔离严格生效：运营/审批员访问 `/api/sandbox/*` 或 `/api/org/members` 一律 `403`，且前端访问 `/sandbox` 呈现原型 `68` 拒绝态；<br>3. 沙箱故障注入真实触发 Worker `TransientJobError → 3次重试 → DLQ → 人工重试恢复` 以及 Rerank 降级；推进沙箱业务日期触发 Scheduler 自动激活并结束已排期促销；<br>4. 单次请求 `trace_id` 串联 HTTP、AgentTask、Job 与 AuditLog，在 `/audit` 页面清晰可查；<br>5. 权限变更（新增/调整/停用）阻止误删最后一名管理员并写审计；<br>6. `docker compose --profile full up -d --build` 全栈镜像构建与健康就绪验收通过，3 视口桌面端核验全部页面无溢出与报错。 |

---

## 五、后续演进预留（阶段 7）

为保持阶段 6 聚焦在“Agent 智能化 + 评测 + 沙箱演示 + 可观测 + 部署”的收官闭环，以下两项分析报告中提出的深水区业务扩展顺延至阶段 7 单独设计数据库迁移与规则：

1. **[P1] 风险分级审批与超时机制**：按退款金额、调价幅度及促销负毛利风险自动路由单级/多级审批策略，并为 `approvals` 增加审批 SLA 超时扫描与自动过期释放互斥锁能力。
2. **[P2] 订单行级售后与库存订单强绑定**：退款下沉至 `order_items` 明细维度并联动退货入库流水，库存 `reserve / release / fulfill` 与真实订单生命周期强关联。
