# CommerceAgent · 电商运营 Agent

CommerceAgent 是一个仅面向桌面端的**可控执行型电商运营 AI Agent 平台**。项目打通了从自然语言理解、多专家只读分析与 RAG 规则检索，到人机协同审批挂起/恢复、异步可靠执行、死信补偿与全链路审计的完整闭环：

```text
自然语言指令 → 意图路由 / Supervisor 多专家只读分析 & RBAC RAG 检索
→ 结构化执行方案预览 → 显式确认送审 → LangGraph interrupt() 断点挂起
→ 人工审批裁决 → Command(resume) 自动唤醒 + Outbox / RabbitMQ 异步投递
→ 执行前二次实时复核 → 业务落库 / 失败指数退避重试与 DLQ 补偿 → 全链路 Trace 审计
```

> 相关文档：[产品设计](docs/product-design.md) · [各阶段实施计划与交付验证报告](docs/deliverables/) · [视觉规范 DESIGN.md](DESIGN.md) · [桌面端原型索引](prototypes/README.md) · [协作约定 AGENTS.md](AGENTS.md)

---

## 核心工程亮点

1. **LangGraph 持久化与原生 HITL 人机协同闭环（阶段 8A）**
   - 基于现有 `SQLAlchemy + asyncpg` 异步连接池自研 `PostgresCheckpointSaver`（[checkpointer.py](backend/app/agent/checkpointer.py)），通过 `0012` 迁移落地 `langgraph_checkpoints` / `langgraph_checkpoint_writes` / `agent_approval_workflows`，显式配置 `JsonPlusSerializer` 白名单。
   - 运营提交高风险单据（促销 / 调价 / 退款）后进入 LangGraph 原生 `interrupt()` 断点挂起；审批中心裁决后自动调用 `Command(resume=...)` 唤醒状态机并向原会话回写结构化结果卡片，前端按需弹出「执行轨迹（State History）」抽屉。
2. **标准 MCP Streamable HTTP 协议化与 Supervisor 多专家编排（阶段 8B）**
   - 基于官方 `mcp` SDK 挂载 `/mcp` Streamable HTTP 服务（[server.py](backend/app/mcp_server/server.py)），暴露 **10 个受控只读业务工具**（强绑定 `shop_id` 作用域与可选 Bearer Token 鉴权，严禁暴露审批裁决或业务表写工具），通过 `AGENT_TOOL_TRANSPORT=local|mcp` 在后端 `.env` 无缝切换传输模式。
   - 实现 `Supervisor` 编排图与 3 个独立编译的专职 Subgraph（`analytics` 经营分析 / `aftersales` 售后风控 / `knowledge` 规则知识库），配合写意图护栏防止误抢占写操作确认，并在 SSE 流中实时发射 `delegate` 与 `subgraph` 进度事件。
3. **多租户隔离 RAG 混合检索、长对话记忆压缩与双层评测（阶段 5B / 6A / 8C）**
   - 基于 PostgreSQL `pgvector`（1024 维向量）+ `TSVECTOR` GIN 词法检索 + RRF 融合 + 百炼 Rerank 精排（超时/故障自动降级），在检索层前置组织、店铺、角色与当前已索引版本隔离。
   - 支持超过 8 条消息自动触发**滑动窗口增量记忆压缩**，提炼实体标签并保留最近原文；配套 36 条场景用例（[cases.json](backend/tests/agent/eval/cases.json)）、12 条 RAG 四路消融用例（[rag_cases.json](backend/tests/agent/eval/rag_cases.json)）与忠实度/引用准确度 Judge 评测脚本（[eval_agent.py](backend/scripts/eval_agent.py)、[eval_rag.py](backend/scripts/eval_rag.py)）。
4. **高可靠异步执行与并发一致性保障（阶段 2–5A）**
   - 采用 **PostgreSQL 事务性 Outbox + RabbitMQ**（`outbox_publisher` / `consumer` / `scheduler` 独立进程），支持指数退避重试、DLX/DLQ 死信人工重试与动态业务时钟驱动促销定时激活/结束。
   - 结合行级 `FOR UPDATE` 锁、`expected_version` 乐观锁与 `Idempotency-Key` 幂等键消除退款、调价与库存并发冲突；审批通过后异步执行前强制进行**二次实时业务复核**（防价格漂移、库存不足或时段冲突）。
5. **全链路可观测、可操控沙箱与桌面端全工作台对齐（阶段 6B / 7 / 9）**
   - 全链路 `trace_id` 贯穿 `HTTP → AgentTask → Job → OutboxEvent → Consumer → AuditLog`，支持跨进程动态沙箱业务时钟与持久化故障注入（`sandbox_fault_rules`）。
   - 前端提供覆盖 13 个业务与治理模块的工作台（含 `⌘K` 全局跨模块搜索、安全富文本渲染、历史会话持久化抽屉与三视口 `1440x900` / `1920x1080` / `2560x1440` 零溢出布局）。

---

## 系统架构图

```mermaid
flowchart TB
    UI["桌面端工作台 (React 19 + Ant Design 5 + ECharts)"]
    API["FastAPI 模块化单体 (/api/* + SSE 流式 + /mcp)"]
    SVC["业务服务层 backend/app/services/ (权限校验 / 行锁 / 幂等 / 二次复核 / 审计)"]

    subgraph AGENT["LangGraph Agent 编排层"]
        SUP["Supervisor 多专家调度 & 写意图护栏"]
        SG["专职 Subgraphs (analytics / aftersales / knowledge)"]
        HITL["HITL 审批状态机 (interrupt / Command resume)"]
        MEM["滑动窗口增量记忆 & Checkpointer"]
    end

    BRIDGE["MCP Bridge (AGENT_TOOL_TRANSPORT: local / mcp)"]

    subgraph PG["PostgreSQL (pgvector)"]
        BIZ["业务核心表 (商品 / SKU / 库存 / 订单 / 促销 / 退款 / 调价 / 审批)"]
        VEC["知识库切片 (pgvector + TSVECTOR)"]
        OUT["Outbox & 异步表 (jobs / outbox_events / audit_logs / sandbox)"]
        CKPT["LangGraph 持久状态 (checkpoints / writes / approval_workflows)"]
    end

    subgraph MQ["RabbitMQ + 独立异步进程"]
        PUB["outbox_publisher"]
        CON["consumer (促销 / 退款 / 调价队列 + DLX/DLQ)"]
        SCH["scheduler (动态时钟排期激活/结束)"]
    end

    UI -->|"HTTPS / Cookie / SSE / ⌘K"| API
    API --> SVC
    API --> AGENT
    SUP --> SG
    SUP --> MEM
    HITL --> MEM
    SG --> BRIDGE
    BRIDGE -->|"本地直调或 Streamable HTTP /mcp"| SVC
    SVC --> BIZ
    SVC --> VEC
    SVC --> OUT
    MEM --> CKPT
    OUT --> PUB
    PUB --> CON
    SCH --> OUT
    CON -->|"执行前二次实时复核"| SVC
    CON -->|"审批通过自动唤醒 Command resume"| HITL
```

---

## 核心安全与架构原则

- **LLM 不直接修改数据库**：模型仅负责意图识别、只读研究总结与生成结构化方案；所有事实数据由受控服务层实时计算，不由模型编造。
- **模块化单体边界**：`backend/app/api/` 与 `backend/app/agent/` 必须经由 `backend/app/services/` 访问业务领域，严禁绕过服务层直接修改业务表。
- **Agent 工具绝不越权审批**：MCP 工具与内部工具物理上不提供任何审批裁决接口；高风险动作必须经由预览确认并由人工审批员在审批中心裁决。
- **执行前二次实时校验**：审批单仅固化提交快照，异步 Consumer 真正执行前必须重新校验当前原价、可售库存、SKU 状态、活动时段冲突与权限。
- **模型渠道隔离**：双 LLM 渠道（DashScope / OpenAI 中转站）与工具传输模式（`local` / `mcp`）仅在后端 `.env` 配置，前端不暴露任何模型或传输切换控件。

---

## 技术栈

| 层 | 技术选型 |
| --- | --- |
| 后端框架 | FastAPI、SQLAlchemy 2.x（Async）、Pydantic v2、PyJWT、Argon2 |
| 数据库与检索 | PostgreSQL 16（`pgvector` + `TSVECTOR` GIN）、Alembic（`0001`–`0013` 迁移）、Redis |
| 异步与消息 | RabbitMQ（`aio-pika`）、PostgreSQL 事务性 Outbox、DLX/DLQ、独立 Publisher / Consumer / Scheduler |
| Agent 与协议 | LangGraph（Supervisor / Subgraph / `BaseCheckpointSaver` / `interrupt()`）、LangChain、官方 `mcp` SDK（Streamable HTTP）、百炼 Embedding / Rerank（含超时降级） |
| 前端工作台 | React 19、TypeScript、Vite 8、React Router 7、TanStack Query 5、Ant Design 5、Apache ECharts 6 |
| 工程与测试 | `ruff`、`mypy`、`pytest` + `testcontainers`、Vitest + Testing Library、Docker Compose |

---

## 阶段交付总览（阶段 0–9）

| 阶段 | 核心交付能力 | 验证报告 |
| --- | --- | --- |
| **阶段 0–1** | FastAPI 骨架、PG/Redis/RabbitMQ 就绪探测、RBAC 组织/店铺/成员鉴权、商品/SKU/库存/订单基础模型与工作台 | [stage1-hardening-walkthrough.md](docs/deliverables/stage1-hardening-walkthrough.md) |
| **阶段 2** | 促销管理、审批中心、行锁与幂等防重排期、审计日志、Agent 多轮追问与显式确认提交闭环 | [stage2-walkthrough.md](docs/deliverables/stage2-walkthrough.md) |
| **阶段 3** | PostgreSQL Outbox + RabbitMQ 异步执行、指数退避重试、DLX/DLQ 死信人工恢复、任务中心与通知中心 | [stage3-walkthrough.md](docs/deliverables/stage3-walkthrough.md) |
| **阶段 4** | 退款售后闭环（并发互斥/二次复核/死信恢复/撤回）、库存 `FOR UPDATE` + 乐观锁流水与低库存预警、售后 Agent | [stage4-walkthrough.md](docs/deliverables/stage4-walkthrough.md) |
| **阶段 5A–5B** | 调价审批执行闭环与价格历史、经营概览/自然日日报/周转与活动复盘 ECharts；`pgvector` + 词法 RRF + Rerank 降级知识库与 RAG 问答 | [stage5a-walkthrough.md](docs/deliverables/stage5a-walkthrough.md) · [stage5b-walkthrough.md](docs/deliverables/stage5b-walkthrough.md) |
| **阶段 6A–6B** | 多步只读研究子图、SSE 真流式与停止生成、32 条黄金评测集；全链路 `trace_id`、动态业务时钟与故障注入沙箱、权限/审计/沙箱页与 Compose 全栈容器编排 | [stage6a-walkthrough.md](docs/deliverables/stage6a-walkthrough.md) · [stage6b-walkthrough.md](docs/deliverables/stage6b-walkthrough.md) |
| **阶段 7A–7B** | 会话 CRUD 持久化（`?session=<id>`）、结构化卡片快照恢复、Token 级流式、`RichMessage` 安全富文本；商品资料与毛利/补货巡检、`research_context` 受控跨轮指代消解（评测扩充至 36 条） | [stage7a-walkthrough.md](docs/deliverables/stage7a-walkthrough.md) · [stage7b-walkthrough.md](docs/deliverables/stage7b-walkthrough.md) |
| **阶段 8A** | 自研 `PostgresCheckpointSaver`（`0012` 迁移）、原生 `interrupt()` / `Command(resume)` 审批挂起与自动唤醒回写、State History 执行轨迹抽屉 | [stage8a-walkthrough.md](docs/deliverables/stage8a-walkthrough.md) |
| **阶段 8B** | 标准 MCP Streamable HTTP `/mcp`（10 只读工具）、`local`/`mcp` 双传输桥接、LangGraph Supervisor + 3 专职 Subgraph 协作编排与前端协作卡片 | [stage8b-walkthrough.md](docs/deliverables/stage8b-walkthrough.md) |
| **阶段 8C** | 滑动窗口长对话增量记忆压缩、RAG 四路检索消融脚本（`eval_rag.py`）、忠实度与引用准确度 Judge 评测脚本（`eval_agent.py --judge`） | [stage8c-walkthrough.md](docs/deliverables/stage8c-walkthrough.md) |
| **阶段 9** | 原型全缺口补齐：`0013` 迁移、`⌘K` 全局搜索弹窗、商品详情/编辑页、新建促销草案页、订单事件时间线、任务阶段 Diff、审计平铺单次调用详情与三视口一致对齐 | [stage9-walkthrough.md](docs/deliverables/stage9-walkthrough.md) |

---

## 目录结构

```text
.
├── AGENTS.md                        # 仓库工程规范、桌面端视口与提交约定
├── DESIGN.md                        # 奶油白 / 黑胶囊 / 芦荟绿桌面视觉规范
├── README.md
├── docker-compose.yml               # PG(pgvector) + Redis + RabbitMQ + full profile 全栈编排
├── .env.example                     # 环境变量模板（含 LLM / Async / MCP 配置）
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── alembic/versions/            # 0001 ~ 0013 数据库迁移脚本
│   ├── app/
│   │   ├── main.py                  # FastAPI 应用入口与 /mcp ASGI 挂载
│   │   ├── core/                    # 配置、异步 DB、错误模型、业务时钟、Trace 日志
│   │   ├── models/                  # SQLAlchemy ORM 模型（含 Checkpoints & Sandbox）
│   │   ├── schemas/                 # Pydantic 请求/响应契约
│   │   ├── api/                     # REST & SSE 路由（含 search / agent / approvals 等）
│   │   ├── services/                # 领域服务层（唯一业务写入口与复核逻辑）
│   │   ├── agent/                   # LangGraph 主图、Checkpointer、HITL、Supervisor、Subgraphs、RAG、Memory、Judge
│   │   ├── mcp_server/              # 官方 FastMCP Streamable HTTP Server & Client
│   │   └── workers/                 # outbox_publisher / consumer / scheduler 独立进程
│   ├── scripts/                     # seed_* 初始化脚本与 eval_agent.py / eval_rag.py 评测脚本
│   └── tests/                       # unit / integration / agent(eval) 测试体系
├── frontend/
│   ├── Dockerfile & nginx.conf      # 生产构建与 Nginx SSE 反代配置
│   ├── src/
│   │   ├── App.tsx & router.tsx     # 桌面端外壳、权限守卫、⌘K 全局搜索触发
│   │   ├── api/queries.ts           # API 客户端、SSE 流式消费与类型定义
│   │   ├── components/              # RichMessage 安全富文本、GlobalSearchModal 等
│   │   └── pages/                   # agent / catalog / orders / promotions / approvals / tasks / notifications / analytics / knowledge / permissions / audit / sandbox / login
│   └── tests/                       # Vitest + Testing Library 组件与端到端交互测试
├── docs/
│   ├── product-design.md            # 核心业务规则、表结构与里程碑事实来源
│   └── deliverables/                # 阶段 1–9 实施计划与验证报告
└── prototypes/                      # 68 张桌面端 UI 原型图与索引
```

---

## 快速启动与部署

### 1. 准备环境变量

首次启动时复制模板（已有 `.env` 请勿覆盖）：

```bash
cp .env.example .env
```

关键配置说明：
- `AUTH_JWT_SECRET`：填入 `openssl rand -hex 32` 生成的独立随机密钥。刷新 Cookie 默认启用 `Secure`，请使用 `localhost` 或 HTTPS；仅在受信任的本地 HTTP 环境下才设为 `AUTH_COOKIE_SECURE=false`。
- `LLM_PROVIDER`：在 `.env` 配置后端大模型渠道（如 `dashscope` 或 `openai_relay`）及对应 `API_KEY`、`DEFAULT_MODEL`。
- `ASYNC_EXECUTION_MODE`：默认为 `outbox`（经 RabbitMQ 异步投递执行）；若需单进程快速调试可设为 `inline`。
- `AGENT_TOOL_TRANSPORT`：默认为 `local`（本地直调受控工具）；设为 `mcp` 则经标准 MCP Streamable HTTP（`MCP_SERVER_URL=http://127.0.0.1:7620/mcp`）调用只读工具。

### 2. 方式 A：一键全栈容器化部署（Docker Compose `full` profile）

确认宿主 `7600–7603`、`7620`、`7630` 端口未被本机开发进程占用后，一条命令拉起数据库、自动迁移与全量种子、Backend API、3 个 Worker 进程与 Nginx SSE 反代前端：

```bash
docker compose --profile full up -d --build
```

- 前端入口：<http://localhost:7630>（Nginx 已针对 `/api/shops/*/agent/query/stream` 关闭缓冲并透传 `X-Trace-Id`）
- 后端就绪检查：<http://localhost:7620/api/health/ready>
- 停止全栈容器（保留数据库卷）：`docker compose --profile full down`

### 3. 方式 B：本地开发分步启动

1. 启动基础设施（宿主端口统一为 `76xx`，避免与常用端口冲突）：

```bash
docker compose up -d
```

| 服务 | 宿主端口 |
| --- | --- |
| PostgreSQL (pgvector) | `7600` |
| Redis | `7601` |
| RabbitMQ | `7602` |
| RabbitMQ 管理台 | `7603` |
| 后端 API / MCP | `7620` |
| 前端开发服务 | `7630` |
| 前端预览服务 | `7631` |

2. 迁移数据库、初始化全阶段演示数据并启动后端：

```bash
cd backend
uv sync
uv run alembic upgrade head
uv run python -m scripts.seed_all       # 幂等初始化 ops.demo / approver.demo / admin.demo 与全阶段沙箱数据
uv run uvicorn app.main:app --host 127.0.0.1 --port 7620
```

3. 当 `ASYNC_EXECUTION_MODE=outbox`（默认）时，在独立终端分别启动 3 个异步进程（`consumer` 并发消费促销、退款与调价队列）：

```bash
cd backend && uv run python -m app.workers.outbox_publisher
cd backend && uv run python -m app.workers.consumer
cd backend && uv run python -m app.workers.scheduler
```

4. 启动前端工作台：

```bash
cd frontend
npm install
npm run dev
```

登录页：<http://localhost:7630/login>（默认沙箱账号初始密码保存在根目录被 Git 忽略的 `.env.demo-login` 中；业务默认固定演示日为 `Asia/Shanghai` `2026-11-21`，样例商品含 `SKU-001` 售价 `¥199.00` / 库存 `300` 件）。

---

## 端到端演示剧本（`ops.demo` / `approver.demo` / `admin.demo`）

1. **HITL 审批挂起、自动唤醒与执行轨迹**：登录 `ops.demo`，在「Agent 对话」发送促销/调价/退款需求并确认送审，点击顶部「执行轨迹」查看 `interrupt()` 挂起断点；切换 `approver.demo` 在「审批中心」批准后切回 `ops.demo`，自动呈现 `Command(resume)` 唤醒恢复的「审批结果自动恢复卡片」与完整 State History。
2. **Supervisor 多专家复合分析与 SSE 流式**：在「Agent 对话」点击或输入复合问题（同时覆盖库存周转、异常订单诊断与店铺规则），观察「Supervisor 多 Agent 协作」徽标、委派子图胶囊、右侧实时数据库事实与命中规则引用。
3. **长对话记忆增量压缩**：同一会话连续进行超过 4 轮（8 条消息）只读查询，对话流上方自动渲染「长对话记忆压缩」摘要条及核心实体胶囊，历史会话抽屉同步显示已压缩消息数。
4. **沙箱故障注入、DLQ 恢复与动态时钟**：登录 `admin.demo` 进入「沙箱管理」，注入 `worker_transient_error` 验证 3 次重试进死信队列并人工重试恢复；或点击「推进 1 天」驱动 `scheduler` 自动激活/结束排期促销。
5. **全链路 Trace 排查与 `⌘K` 全局搜索**：按 `⌘K`（或 `Ctrl+K`）唤起全局搜索弹窗直达商品/订单/活动详情；在「审计与调用记录」按 `Trace ID` 串联 HTTP、Agent 工具调用平铺详情与业务变更前后 Diff。

---

## 测试、代码规范与评测门禁

### 1. 自动化检查命令

```bash
# 后端代码规范、静态类型与迁移一致性
cd backend && uv run ruff check app tests scripts
cd backend && uv run mypy app scripts
cd backend && uv run alembic check

# 后端全量测试（依赖 Docker Testcontainers 与本机 RabbitMQ 7602）
cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q
# 仅运行单元测试
cd backend && uv run pytest tests/unit -q

# 前端测试与生产构建
cd frontend && npm test -- --run
cd frontend && npm run build
```

### 2. Agent 与 RAG 离线评测命令

```bash
# 1) RAG 四路检索消融（vector_only / lexical_only / rrf / rrf_rerank）
cd backend && uv run python scripts/eval_rag.py --mode offline

# 2) Agent 规则裁判（忠实度与引用准确度）
cd backend && uv run python scripts/eval_agent.py --judge --judge-mode rule

# 3) 黄金场景集离线评测（需配置 LLM 时可切换 --mode online）
cd backend && uv run python scripts/eval_agent.py --mode offline
```

### 3. 最近一次全量门禁实测结果（阶段 9 收官）

| 门禁项 | 实测结果 |
| --- | --- |
| `alembic check` | `No new upgrade operations detected.`（exit 0） |
| `ruff check app tests scripts` | `All checks passed!`（exit 0） |
| `mypy app scripts` | `Success: no issues found in 124 source files`（exit 0） |
| 后端 `pytest -q` | `87 passed`（0 failed / 0 skipped） |
| 前端 `vitest` | `18` 个测试文件、`59 passed`（exit 0） |
| 前端 `npm run build` | `tsc && vite build` 零错误通过 |
| RAG 离线消融 & Judge 门禁（阶段 8C） | `rrf_rerank` 12 样本（10 正例）`Recall@3=1.00`、`MRR@3=1.00`、RBAC 越权 `0`；Rule Judge 8 样本裁决准确率 `100.0%`、幻觉检出率 `100.0%` |

---

## 参与开发

- 修改前先阅读 [AGENTS.md](AGENTS.md)、[docs/product-design.md](docs/product-design.md) 和 [DESIGN.md](DESIGN.md)。
- 遵循模块化单体边界：后端 API 与 Agent 工具必须经 `backend/app/services/` 执行业务访问，严禁越过服务层或赋予 Agent 审批裁决能力。
- 后端测试放在 `backend/tests/`，前端测试放在 `frontend/tests/`。
- 不要提交 `.env`、密钥、本地日志、`.DS_Store` 或 `.playwright-mcp/`。
