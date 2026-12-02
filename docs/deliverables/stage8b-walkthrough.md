# 阶段 8B 交付验证报告（标准 MCP Server & Client + LangGraph Supervisor & 多 Subgraph 编排）

> 验证日期：2026-12-01  
> 验证范围：官方 MCP Python SDK Streamable HTTP Server、MCP Client 与本地/MCP 双通道桥接、LangGraph Supervisor + 3 个独立编译的专职 Subgraph，以及前端 Supervisor 多 Agent 协作卡片。

---

## 1. 交付能力汇总

1. **标准 MCP Streamable HTTP Server 与 Client（后端受控工具协议化）**
   - 引入官方 `mcp==1.30.0`（`backend/pyproject.toml`），扩展 `backend/app/core/config.py`（`agent_tool_transport`、`mcp_server_url`、`mcp_auth_token`）与 `.env.example`（不修改 `.env`，也不在前端暴露切换控件）。
   - 新增 `backend/app/mcp_server/server.py` 与 `backend/app/mcp_server/__main__.py`：通过 `FastMCP(..., stateless_http=True, json_response=True)` 暴露 **10 个受控只读业务工具**（`query_sales`、`get_analytics_overview`、`get_daily_report`、`get_inventory_turnover`、`get_catalog_health`、`list_promotions`、`get_promotion_review`、`query_catalog`、`query_order`、`search_knowledge`），强制携带 `shop_id` 租户作用域与可选 Bearer Token 鉴权，**严禁暴露任何审批裁决或业务表写工具**。
   - 在 `backend/app/main.py` 将可复用的 MCP ASGI Dispatcher 挂载至 `/mcp`（每次 FastAPI `lifespan` 启动独立管理 `mcp_server.session_manager.run()`，兼容 `TestClient` 多用例隔离复用）。
   - 新增 `backend/app/mcp_server/client.py`（`CommerceMCPClient`）与 `backend/app/agent/mcp_bridge.py`，将 `backend/app/agent/research.py` 与 `backend/app/agent/graph.py` 接入统一只读传输桥接层，支持通过 `.env` 配置无缝切换本地直调或标准 MCP 协议调用。
2. **LangGraph Supervisor + 3 个专职 Subgraph 协作编排**
   - 新增三个独立编译的 LangGraph `StateGraph` Subgraph：
     - `backend/app/agent/subgraphs/analytics_subgraph.py`（经营分析 / 库存周转 / 活动复盘 / 资料与补货巡检）
     - `backend/app/agent/subgraphs/aftersales_subgraph.py`（订单与异常订单售后诊断）
     - `backend/app/agent/subgraphs/knowledge_subgraph.py`（RBAC 混合检索店铺规则与政策文档）
   - 新增 `backend/app/agent/supervisor.py`：提供 `detect_supervisor_domains` 多领域识别器与写操作动作护栏（显式促销/调价/退款写意图与确认语句绝不抢占），编译 `supervisor_graph` 依序调度多个专职 Subgraph，生成带 `orchestration_mode="supervisor"`、`delegated_agents`、跨领域事实与建议，并保留 `order_result` 与 `knowledge.citations` 的联合结构化响应。
   - 接入 `backend/app/agent/graph.py` 与 `backend/app/schemas/agent.py`，并在流式 SSE 中发射 `delegate` 与 `subgraph` 阶段进度事件。
3. **前端 Supervisor 多 Agent 协作卡片**
   - 更新 `frontend/src/pages/agent/index.tsx` 与 `index.module.css`：在跨领域分析结果卡片顶部显示芦荟绿徽标「Supervisor 多 Agent 协作」、渲染「委派子图：」专家胶囊行与复合结果下的「关联异常订单诊断」「命中规则引用」区块；右侧「数据库事实」栏展示「协同编排」、售后订单与命中规则统计；欢迎页新增「多 Agent 复合分析（周转 + 异常订单 + 规则）」示例按钮。

---

## 2. 自动化门禁与实时协议实测

| 检查项 | 命令 / 方式 | 结果 |
| --- | --- | --- |
| 后端 Lint | `cd backend && uv run ruff check app tests scripts` | 通过（0 错误） |
| 后端静态类型 | `cd backend && uv run mypy app scripts` | 通过（`117` 个源文件 0 错误） |
| 数据库迁移一致性 | `cd backend && uv run alembic check` | 通过（`No new upgrade operations detected.`） |
| 后端全量测试 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q` | 通过（`81 passed`，含新增 `test_stage8b_mcp_supervisor.py` 2 项集成测试） |
| 实时 `/mcp` Streamable HTTP 探活 | `CommerceMCPClient(server_url="http://127.0.0.1:7620/mcp")` 连接运行中 `uvicorn` | 通过（`tools/list` 列出全部 10 个只读工具，`tools/call query_sales` 返回 `SKU-001` 真实数据） |
| 前端单测与组件测试 | `cd frontend && npm test -- --run` | 通过（`16` 个测试文件、`52 passed`，含新增 `stage8b_supervisor.test.tsx`） |
| 前端 TypeScript & 打包 | `cd frontend && npm run build` | 通过（`tsc && vite build` 零错误） |

---

## 3. 真实桌面浏览器三视口端到端实测

在本地全栈服务（后端 `127.0.0.1:7620` + 前端 `127.0.0.1:7630`）上由 `ops.demo` 实测完整跨领域协作流程（会话 `?session=18`，任务 `T-24`）：
1. **初始空会话页（`1440x900`）**：确认「多 Agent 复合分析（周转 + 异常订单 + 规则）」示例按钮正常呈现，且 `html` / `body` 均为 `1440x900`，零横向溢出与零全局纵向滚动。
2. **多 Agent 协同流式执行与字段验收**：
   - 页面呈现「Supervisor 多 Agent 协作」芦荟绿徽标、「委派子图：经营分析专家 / 售后风控专家 / 规则知识库专家」、完整「数据库事实」与「运营建议（非自动执行）」；
   - 同屏联动渲染「关联异常订单诊断（2 笔）」（`ORD-20261111-02`、`ORD-20261111-01`）与「命中规则引用（4 条）」（`DOC-003 V2`、`DOC-001 V3`、`DOC-002 V2`）；
   - 右侧「数据库事实」栏完整显示「协同编排」、分析窗口、统计口径与多步只读工具耗时轨迹。
3. **三视口零溢出与控制台校验**：
   - 在协同结果页分别切换 `1440x900`、`1920x1080`、`2560x1440`：`horizontalScrollDelta = 0`，均无任何横向溢出；
   - 业务/运行时 Console Errors 为 `0`（仅 1 条 antd v5 与 React 19 兼容性 Warning），业务查询与流式分析全程无 4xx/5xx 请求失败。
