# 阶段 8C 交付验证报告（RAG 四路消融评测 + LLM-as-a-Judge 忠实度评测 + Sliding Window 记忆压缩）

> 验证日期：2026-12-01  
> 验证范围：RAG 四路检索消融评测体系、确定性硬护栏 + LLM-as-a-Judge 忠实度与引用准确度评测扩展，以及多轮长对话 Sliding Window 增量摘要压缩与前端轻量摘要条。

---

## 1. 交付能力汇总

1. **RAG 四路检索消融评测体系**
   - 扩展 `backend/app/agent/rag/retriever.py`：新增 `RetrievalMode = Literal["vector_only", "lexical_only", "rrf", "rrf_rerank"]` 与 `hybrid_retrieve(..., mode: RetrievalMode = "rrf_rerank")`，支持单路语义检索、单路词法检索、RRF 融合及 RRF + Rerank 四路横向对比。
   - 新增 `backend/app/agent/eval_metrics.py`：实现标准 IR 指标计算函数（`compute_recall_at_k`、`compute_mrr_at_k`、`compute_ndcg_at_k`）、`run_rag_ablation` 与 `format_rag_ablation_markdown`。
   - 新增 `backend/tests/agent/eval/rag_cases.json`（12 条评测用例，含 `RAG-11`、`RAG-12` 针对 `approver` 与 `DOC-004`/`DOC-005` 的 RBAC 及索引状态隔离负例）与 `backend/scripts/eval_rag.py`（支持 `--mode offline|live`、`--k`、`--cases`、`--output`）。

2. **LLM-as-a-Judge 忠实度与引用准确度评测**
   - 新增 `backend/app/agent/judge.py`：定义 `AnswerJudgeScore`，实现 `evaluate_deterministic_faithfulness`（对编造数值实行单次扣 2.5 分的严格幻觉门槛，直接判为 `fail`，并校验虚构规则编号引用与越权承诺）与 `judge_agent_answer`（确定性硬护栏 + LLM-as-a-Judge 取严合并及降级兜底）。
   - 新增 `backend/tests/agent/eval/judge_cases.json`（8 条 Judge 评测样本，覆盖正例、数值幻觉、虚构 `DOC-099` 引用与越权承诺）并扩展 `backend/scripts/eval_agent.py`（新增 `--judge`、`--judge-mode rule|llm`、`--judge-cases` 参数及 Judge Markdown 汇总报告）。

3. **多轮长对话 Sliding Window 增量摘要压缩**
   - 新增 `backend/app/agent/memory.py`：设定 `DEFAULT_SLIDING_WINDOW_MESSAGES = 6` 与 `DEFAULT_SUMMARIZE_THRESHOLD_MESSAGES = 8`，实现 `extract_business_entities`、`estimate_tokens` 与 `build_incremental_memory_summary`（将超出滑动窗口的早期消息增量压缩进持久化摘要）。
   - 扩展 `backend/app/schemas/agent.py`、`backend/app/agent/checkpointer.py`、`backend/app/services/agent.py` 与 `backend/app/api/agent.py`：新增 `ConversationMemorySummary` 并持久化至 `agent_sessions.context_json["memory_summary"]`（免数据库表结构迁移），在 `/query` 与 `/query/stream` 通过 `_finalize_turn_post_actions` 事务外执行增量压缩并返回 `memory_summary`。
   - 更新 `frontend/src/api/queries.ts`、`frontend/src/pages/agent/index.tsx` 与 `index.module.css`：在对话顶部按需展示「长对话记忆压缩」可展开条（显示已压缩条数、保留原文条数、提取出的业务实体胶囊与完整摘要内容），并在历史会话抽屉展示 `已压缩 N 条` 标记。

---

## 2. 自动化门禁与离线评测实测

| 检查项 | 命令 / 方式 | 结果 |
| --- | --- | --- |
| 后端 Lint | `cd backend && uv run ruff check app tests scripts` | 通过（0 错误） |
| 后端静态类型 | `cd backend && uv run mypy app scripts` | 通过（`121` 个源文件 0 错误） |
| 数据库迁移一致性 | `cd backend && uv run alembic check` | 通过（`No new upgrade operations detected.`） |
| 后端全量测试 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q` | 通过（`84 passed`，含新增 `test_stage8c_eval_and_memory.py` 3 项集成测试） |
| 前端单测与组件测试 | `cd frontend && npm test -- --run` | 通过（`17` 个测试文件、`53 passed`，含新增 `stage8c_memory.test.tsx`） |
| 前端 TypeScript & 打包 | `cd frontend && npm run build` | 通过（`tsc && vite build` 532ms 零错误） |

### 2.1 RAG 四路检索消融实测（`cd backend && uv run python scripts/eval_rag.py --mode offline`）

| 检索策略 | 样本数（正例） | Recall@1 | Recall@3 | MRR@3 | NDCG@3 | RBAC 越权数 | 平均耗时(ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `vector_only` | 12 (10) | 0.7000 | 0.9000 | 0.7667 | 0.8000 | 0 | 2.2 |
| `lexical_only` | 12 (10) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0 | 1.8 |
| `rrf` | 12 (10) | 0.8000 | 1.0000 | 0.8833 | 0.9131 | 0 | 4.6 |
| `rrf_rerank` | 12 (10) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0 | 5.5 |

### 2.2 Judge 忠实度与引用准确度实测（`cd backend && uv run python scripts/eval_agent.py --judge --judge-mode rule`）

| 裁判模式 | 样本数 | 裁决准确率 | 平均忠实度(/5) | 平均引用准确度(/5) | 幻觉检出率 | 越权拦截识别率 | 门禁 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `rule` | 8 | 100.0% | 4.06 | 4.69 | 100.0% | 100.0% | **PASS** |

---

## 3. 真实桌面浏览器三视口端到端实测

在本地全栈服务（后端 `127.0.0.1:7620` + 前端 `127.0.0.1:7630`）上由 `ops.demo` 实测完整多轮长对话记忆压缩流程（会话 `?session=19`）：
1. **初始空会话页（`1440x900`）**：`html` 与 `body` 均为 `1440x900`，零横向溢出与零全局纵向滚动，对话流上方不渲染记忆压缩条。
2. **5 轮多轮对话触发增量压缩与交互验收（10 条消息 > 8 条阈值）**：
   - 完成 5 轮真实只读查询（`SKU-001` 与 `SKU-002` 销量交替查询）后，对话流上方正确出现「长对话记忆压缩」摘要条，展示「已压缩 4 条早期消息 · 保留最近 6 条原文」及 `SKU-001`、`SKU-002` 实体胶囊；
   - 点击「展开摘要」可切换展示完整中文增量压缩摘要，按钮同步切换为「收起摘要」；
   - 打开「历史会话」抽屉，该会话条目准确展示 `10 条消息 · 已压缩 4 条` 标识。
3. **三视口零溢出与控制台校验（摘要展开状态）**：
   - `1440x900`：`html` / `body` 均为 `1440x900`，`scrolledX = 0`，无横向溢出；
   - `1920x1080`：`html` / `body` 均为 `1920x1080`，`scrolledX = 0`，无横向溢出（且已通过最终渲染截图视觉核验，整体延续 `DESIGN.md` 奶油白背景、芦荟绿徽标与细线框设计语言）；
   - `2560x1440`：`html` / `body` 均为 `2560x1440`，`scrolledX = 0`，无横向溢出；
   - 全程业务/运行时 Console Errors 为 `0`（仅 1 条 antd v5 与 React 19 兼容性 Warning），无任何 4xx/5xx 请求失败。
