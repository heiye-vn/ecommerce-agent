# 阶段 8 实施计划（AI Agent 工程进阶：8A / 8B / 8C）

> 本文档为阶段 8（纯 AI Agent 工程架构进阶）总实施计划，拆分为 **8A → 8B → 8C** 三个独立可验收子阶段逐步落地。全阶段严守既有红线：
> - 模块化单体边界：`backend/app/api/` 与 `backend/app/agent/` 必须通过 `backend/app/services/` 访问业务领域，Agent 工具绝不执行审批裁决；
> - 模型切换保留在后端 `.env`，严禁在 UI 暴露切换控件；
> - 仅桌面端适配，`1440x900` / `1920x1080` / `2560x1440` 三视口零横向溢出、核心单屏零意外纵向溢出；
> - 视觉遵循 `DESIGN.md`（奶油白画布 `#FBFBF5`、纯白卡片 `#FFFFFF`、细线边框 `#E4E4E7`、纯黑胶囊按钮 `#000000`、芦荟绿 `#C1FBD4`/`#D4F9E0`）。

---

## 阶段 8A：LangGraph 原生进阶（Checkpointer + `interrupt()` 人机协同恢复 + State History）

### 目标
将 LangGraph 从无状态单轮图调用升级为基于 PostgreSQL Checkpointer 的可持久化、可断点挂起与审批后恢复执行、可回溯 State History 的工业级工作流引擎。

### 核心设计
1. **基于 SQLAlchemy + `asyncpg` 自研标准 `PostgresCheckpointSaver`**
   - 继承 `langgraph.checkpoint.base.BaseCheckpointSaver[str]`，复用现有异步连接池与 Alembic 迁移体系（零新增原生 psycopg 依赖冲突）。
   - Alembic `0012_langgraph_checkpoints.py` 新增三张表：
     - `langgraph_checkpoints`：存储线程 `thread_id`、命名空间 `checkpoint_ns`、快照 `checkpoint_id`、父快照 `parent_checkpoint_id`、msgpack 二进制负载与可查询 `metadata_json`；
     - `langgraph_checkpoint_writes`：存储节点写入缓冲（含 `__error__`、`__scheduled__`、`__interrupt__`、`__resume__` 负索引专用通道）；
     - `agent_approval_workflows`：桥接 `AgentSession`、`Approval` 与挂起 `thread_id`，记录中断负载、恢复结果、回写消息与状态机。
   - `JsonPlusSerializer` 显式注册项目 Schema 模块至 `allowed_msgpack_modules`，消除反序列化告警。
2. **原生 `interrupt()` / `Command(resume=...)` 审批挂起与恢复闭环**
   - 运营确认送审（无论是通过对话确认还是预览卡片直接送审）并成功生成审批单后，以 `thread_id = f"shop-{shop_id}-session-{session_id}-approval-{approval_id}"` 启动 HITL 审批状态机并执行到 LangGraph 原生 `interrupt(...)` 断点挂起落库。
   - 审批员在审批中心通过或驳回（业务事务提交后），服务端自动以 `Command(resume=...)` 唤醒对应 `thread_id` 图执行收尾总结节点，并将 `kind="approval_resumed"` 结构化卡片自动追加写回原 `AgentSession` 对话流。
   - 若待审批单在审批前撤回，关联挂起工作流同步置为 `cancelled`。
3. **State History 可观测性与前端交互**
   - 新增只读端点 `GET /api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints`，返回主对话图与所有关联审批工作流的 State History 时间线。
   - 前端 Agent 工作台增加按需拉取的「执行轨迹」抽屉（保持首屏零额外请求契约）与「审批结果自动恢复卡片」，历史会话抽屉新增「待审批恢复」徽标。

---

## 阶段 8B：标准 MCP Server 封装 + LangGraph Supervisor & 多 Subgraph 协作编排

### 目标
打通标准 Model Context Protocol（MCP）工具协议生态，并将单图编排升级为支持跨领域复合任务的 Supervisor + 多专职 Subgraph 架构。

### 核心设计
1. **标准 MCP Server & Client 接入**
   - 引入官方 `mcp` Python SDK，新增 `backend/app/mcp_server/`，以 **Streamable HTTP** 协议暴露只读检索与受控预览工具（全部经由 `backend/app/services/` 调用并强制校验店铺隔离，严禁暴露审批裁决工具）。
   - 支持挂载至 FastAPI 子路由（`/mcp`）或独立运行，并通过 `.env` 配置项（`AGENT_TOOL_TRANSPORT=local|mcp`）支持本地直调与 MCP Client 动态工具发现/调用无缝切换。
2. **LangGraph Supervisor + 专职 Subgraph 编排**
   - 将单图中的分析、售后与规则检索拆分为 3 个独立编译的 Subgraph：`analytics_subgraph`、`aftersales_subgraph`、`knowledge_subgraph`。
   - 新增 `supervisor` 编排节点处理跨领域复合诉求（如“结合售后规则分析近期异常订单并给出活动复盘建议”），同时保留单意图快速通道以确保既有 36 条黄金评测与全部单测兼容。

---

## 阶段 8C：RAG 量化消融评测 + LLM-as-a-Judge + 多轮记忆压缩

### 目标
建立可量化的检索增强生成评测闭环与受控长对话上下文窗口治理能力。

### 核心设计
1. **RAG 检索四路消融评测**
   - 新增 `backend/scripts/eval_rag.py` 与标准检索评估集，定量对比 `vector_only`、`lexical_only`、`rrf`、`rrf_rerank` 四种策略的 Recall@K、MRR@K、NDCG@K 与耗时指标。
2. **LLM-as-a-Judge 忠实度与引用准确度评测**
   - 扩展 `backend/scripts/eval_agent.py`，引入自动化裁判（离线确定性桩 + 真实模型双模式）评估数据库事实忠实度（零数值幻觉）、知识库引用准确度与安全边界。
3. **长对话 Sliding Window + 增量摘要压缩**
   - 在 `backend/app/services/agent.py` 实现滑动窗口（最近 K 轮原文）+ 超阈值自动增量摘要压缩，固化保留 SKU、订单号、审批单号及已确认上下文，控制多轮 Prompt Token 预算并支持前端查看记忆摘要。

---

## 门禁与交付约定
- 每个子阶段完成后均需通过：
  - `uv run ruff check app tests scripts`
  - `uv run mypy app scripts`
  - `uv run alembic check`
  - `TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q`
  - `npm test -- --run && npm run build`
  - 桌面三视口（`1440x900` / `1920x1080` / `2560x1440`）真实浏览器联调截图验收
- 每个子阶段分别归档至 `docs/deliverables/stage8a-walkthrough.md`、`stage8b-walkthrough.md`、`stage8c-walkthrough.md`。
