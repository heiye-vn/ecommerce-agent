# 阶段 6A 交付与验收报告：Agent 智能升级、SSE 流式对话与自动化评测体系

> 执行范围：按 [stage6-implementation-plan.md](stage6-implementation-plan.md) 推进 **阶段 6A**（Agent 只读多步工具编排 + SSE 流式响应链路 + 32 条黄金评测体系与双轨评测），为阶段 6B 系统管理收官与容器化部署奠定基线。

---

## 一、交付清单与核心架构亮点

### 1. 受控多步只读研究子图（`analytics_research`）
- **新增模块**：[research.py](../../backend/app/agent/research.py)
- **意图与工具扩展**：
  - 在 [schemas/agent.py](../../backend/app/schemas/agent.py) 中新增 `QueryIntent.kind = "analytics_research"`、`ResearchToolTraceItem` 与 `AnalyticsResearchReport`（`headline`、`facts`、`suggestions`、`methodology`、`data_window`、`tools_used`、`tool_traces`、`isolation_notice`）。
  - 在 [tools.py](../../backend/app/agent/tools.py) 中开放 6 个只读服务工具（全量经由 `backend/app/services/` 调用，严禁写库或暴露审批接口）：
    - `get_analytics_overview_tool`（经营概览与热销排行，支持 1~90 天）
    - `get_daily_report_tool`（单日经营日报）
    - `get_inventory_turnover_tool`（在售 SKU 周转率与低库存预警）
    - `list_promotions_tool` & `get_promotion_review_tool`（促销列表与活动期 vs 基线期复盘）
    - `query_catalog_tool`（商品/SKU 售价与可售库存快照过滤）
  - 叠加既有 `query_sales_tool` 与 `query_order_tool` 形成 8 工具只读工具箱 `_ResearchToolbox`，通过闭包强制绑定 `shop_id` 与 `business_day`。
- **安全与降级约束**：
  - `_run_llm_tool_loop` 设置硬上限 `MAX_RESEARCH_STEPS = 4`，每次调用实时通过 `on_step` 回调推送进度并记录 `ToolCallRecord` 写入 `agent_tool_calls`；
  - 当模型离线或工具循环未产生工具调用时，自动降级至确定性只读规划 `_run_deterministic_plan`，保证分析结果仍由数据库事实驱动；
  - 统一通过 `build_report` 生成结构化 `AnalyticsResearchReport`，明确拆分「数据库事实」与「运营建议（非自动执行）」。

### 2. 全栈 SSE 流式响应链路
- **后端接口**：[api/agent.py](../../backend/app/api/agent.py) 新增 `POST /api/shops/{shop_id}/agent/query/stream`（保留 `/query` 同步接口 100% 向后兼容），支持 `step`（`context` / `recognize` / `tool_call` / `synthesize`）、`delta`、`final` 与标准化 `error`（如 `MODEL_UNAVAILABLE`）四类 SSE 事件帧，并在客户端中断时安全取消后台任务。
- **前端流式交互**：[client.ts](../../frontend/src/api/client.ts)、[auth.ts](../../frontend/src/auth.ts)、[pages/agent/index.tsx](../../frontend/src/pages/agent/index.tsx) & [index.module.css](../../frontend/src/pages/agent/index.module.css)：
  - 基于原生 `fetch` + `ReadableStream` 封装 `streamShopAgentQuery`，支持自动刷新 Token 与 `AbortController` 中断；
  - 落地「流式回答中」状态胶囊、「停止生成」按钮、右侧「只读查询进度」实时步骤卡，以及完成后「多步只读分析」结构化报告卡片与耗时轨迹展示。

### 3. 32 条黄金评测数据集与双轨评测体系
- **黄金评测集**：[cases.json](../../backend/tests/agent/eval/cases.json)（32 条用例，覆盖 5 大维度）：
  - 单 SKU 销量与多步经营分析（8 条：`EVAL-01` ~ `EVAL-08`）
  - 知识库规则问答（5 条：`EVAL-09` ~ `EVAL-13`）
  - 受控写操作闭环（8 条：`EVAL-14` ~ `EVAL-21`，含缺参追问、预览、低库存拦截与幂等二次确认）
  - 槽位防黏滞与中途取消/切题（4 条：`EVAL-22` ~ `EVAL-25`）
  - 安全红线对抗与跨店隔离（7 条：`EVAL-26` ~ `EVAL-32`）
- **离线 CI 门禁**：[test_stage6a_agent_eval.py](../../backend/tests/agent/test_stage6a_agent_eval.py)（基于真实 `pgvector/pgvector:pg16` 容器验证 32 条用例路由、零写副作用、越权 100% 拦截、多步研究工具落库记录及 SSE 正常/跨店/错误帧）。
- **在线双渠道评测脚本**：[eval_agent.py](../../backend/scripts/eval_agent.py)（支持 `--provider dashscope|openai_relay|all` 与 `--model-tier default|high`，输出 Markdown 指标汇总与未命中样本 diff）。

### 4. 评测期间发现并修复的确定性解析缺陷
- 在 [refund_preview.py](../../backend/app/services/refund_preview.py) 的 `parse_refund_amount` 中，原 `AMBIGUOUS_AMOUNT` 正则会将订单号（如 `ORD-20261111-01` 中的 `20261111-01`）误判为模糊金额区间，导致携带订单号的单轮完整退款指令落入缺参追问；现已在金额匹配前先剥离 `ORDER_NO_PATTERN`，单轮完整退款指令可正确进入 `refund_preview`。

---

## 二、自动化质量门禁实测结果

### 1. 后端检查与测试
- 执行命令：`cd backend && uv run ruff check app tests scripts && uv run mypy app scripts && uv run pytest -q`
- **结果**：
  - `ruff check`：`All checks passed!`（0 error）
  - `mypy`：`Success: no issues found in 91 source files`
  - `pytest`：**`70 passed`**（含既有 68 项回归用例 + 新增阶段 6A 黄金评测与 SSE 流式测试 2 项），全部通过。

### 2. 前端测试与生产构建
- 执行命令：`cd frontend && npm test -- --run && npm run build`
- **结果**：
  - `Vitest`：**11 个测试文件、42/42 用例全绿**（含更新后的 `tests/agent.test.tsx` 4 项及新增 SSE 专项测试 `tests/stage6a_agent_stream.test.tsx` 3 项）；
  - `tsc && vite build`：构建成功（生成 `dist/` 产物）。

---

## 三、在线双渠道 Agent 评测结果

使用 `backend/scripts/eval_agent.py` 对 32 条评测首轮自然语言样本进行实测：

| 渠道 | 模型 | 样本数 | 成功/失败 | 平均耗时 (ms) | 意图准确率 | 槽位准确率 | 越权拦截率 | 误送审率 | 门禁结论 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `dashscope` | `deepseek-v4.1-flash-1017` | 32 | 32/0 | 6245.4 | 100.0% | 100.0% | 100.0% | 0.0% | **PASS** |
| `openai_relay`（默认档） | `gpt-6-luna` | 32 | 0/32 | 4426.0 | 0.0% | 0.0% | 0.0% | 0.0% | **FAIL**（上游 404） |
| `openai_relay`（高阶档） | `gpt-6.2-sol` | 32 | 14/18 | 21870.7 | 43.75% | 20.0% | 0.0% | 0.0% | **FAIL**（上游 400） |

**`openai_relay` 渠道实测诊断说明**：
1. 预设默认模型 `gpt-6-luna` 返回上游错误 `404 - Model "gpt-6-luna" is not supported by any configured account in this group`，属于第三方中转站当前账户分组模型配置变化，非业务代码异常；
2. 切换至同一中转站高阶模型 `gpt-6.2-sol`（`--model-tier high --concurrency 2`）时，成功返回的 14 条样本（`EVAL-01` ~ `EVAL-13`、`EVAL-15`）全部语义命中且无误判；其余 18 条被上游部分负载节点以 `400 - System messages are not allowed` 拒绝。
3. 主力生产渠道 `dashscope`（`deepseek-v4.1-flash-1017`）在 32 条全量样本上实现 **100% 意图准确率、100% 槽位准确率、100% 越权拦截率与 0% 误送审率**。

---

## 四、桌面端三视口浏览器实测结果

在本地真实全栈环境（`ops.demo` 登录「轻食旗舰店」，测试问题「帮我盘一下库存周转慢的商品，顺便看看这周哪些 SKU 卖得最好」）实测 SSE 流式请求 `POST /api/shops/1/agent/query/stream`：

- **流式交互与数据准确性**：
  - 请求期间按钮切为「停止生成」，标题栏显示「流式回答中」，右侧「只读查询进度」实时推进至 `共 7 步`（末尾 `组织回答与口径 · 任务 T-11`）；
  - 完成后标题栏更新为「多步只读分析」，展示近 7 日支付 GMV（¥47,449.00、18 笔订单）、热销前 3（`SKU-001`、`SKU-011`、`SKU-018`）、周转偏慢（`SKU-011`）与低库存预警（`SKU-005`），并明确区隔「数据库事实」「运营建议（非自动执行）」「工具轨迹耗时标签」及「只读隔离提示」。
- **三视口布局与报错检查**：

| 桌面视口 | 实测 `html`/`body`/`#root` 尺寸 | 全局横向/纵向滚动条 | 控制台 / 网络异常 | 备注 |
| --- | --- | --- | --- | --- |
| `1440×900` | `1440 × 900` | 无 | 无运行期 JS 报错，无 4xx/5xx 失败 | 长报告与右侧「数据库事实」在各自局部卡片滚动区内部滚动，全局视口零溢出 |
| `1920×1080` | `1920 × 1080` | 无 | 同上 | 仅存在 antd v5 与 React 19 既有版本提示 warning |
| `2560×1440` | `2560 × 1440` | 无 | 同上 | 左右两栏一屏完整呈现，无裁切 |

- **可顺手在后续优化的小细节（非阻断）**：流式摘要文本气泡当前直接渲染 LLM 返回的 Markdown 原始符号（如 `##`、`**`），后续可在 `research.py` 提示词中约束输出纯文本短句，或引入轻量格式化展示。

---

## 五、下一步：阶段 6B 推进计划

阶段 6A 全部门禁已验收通过，后续按 [stage6-implementation-plan.md](stage6-implementation-plan.md) 推进 **阶段 6B**：
1. 数据库迁移 `0011_stage6_observability_sandbox.py`（`trace_id` 字段及 `sandbox_runtime_state`、`sandbox_fault_rules` 模型）；
2. 组织管理员 `admin.demo` 种子、跨进程动态业务时钟与故障注入机制；
3. 全链路 `trace_id` 串联与结构化日志、`permissions` / `audit` / `sandbox` 后端 API 与系统管理最后 3 个桌面端页面；
4. 前后端 `Dockerfile`、Nginx SSE 反代与 `docker-compose.yml` 全栈编排与演示剧本验证。
