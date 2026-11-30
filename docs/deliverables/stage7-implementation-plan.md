# 阶段 7 实施计划：Agent 会话持久化、流式体验升级与「分析 → 行动」闭环

> 本阶段承接阶段 0–6 全闭环交付基线，按 **7A（会话持久化与流式体验） → 7B（「分析 → 行动」联动与商品运营巡检/补货）** 两步渐进交付。全程零破坏性数据库迁移（7A/7B 均复用既有 `agent_sessions.context_json` 与 `agent_messages.metadata_json`），严格遵守 `AGENTS.md` 模块化单体边界（`api/` 与 `agent/tools.py` 只能调用 `services/`，Agent 工具绝不执行审批裁决）。

---

## 一、阶段 7A：Agent 会话持久化管理与流式对话体验打磨

### 1.1 业务目标
1. 补齐 `agent_sessions` 与 `agent_messages` 的会话列表、详情恢复、重命名与级联删除接口，解决刷新页面丢失对话上下文与方案卡片的问题。
2. 将 SSE 流式链路升级为真实模型 Token 级流式吐字（覆盖 `knowledge_qa` 与 `analytics_research` 总结生成），同时保留确定性模板路径与离线降级路径的无重复推送兜底。
3. 前端新增安全富文本渲染（无 `dangerouslySetInnerHTML`）、多轮消息流、URL `?session=<id>` 自动恢复与「历史会话」抽屉。

### 1.2 后端设计（零数据库迁移）
- **Schema 扩展**（`backend/app/schemas/agent.py`）：
  - `AgentSessionSummary`：`id`、`shop_id`、`title`、`message_count`、`last_kind`、`has_pending_plan`、`awaiting_follow_up`、`created_at`、`updated_at`。
  - `AgentSessionMessageItem`：`id`、`role`、`content`、`created_at`、`answer: AgentAnswer | None`。
  - `AgentSessionDetail`：会话元信息、待确认/待补参状态标记及按时间升序的完整 `messages`。
  - `AgentSessionRenameRequest`、`AgentSessionDeleteResponse`。
- **服务层扩展**（`backend/app/services/agent.py`）：
  - 升级 `record_turn`：先创建并 flush `AgentTask` 获取 `task_id`，将包含 `session_id` 与 `task_id` 的完整 `AgentAnswer` 快照写入助手消息 `metadata_json["answer"]`，并显式更新 `agent_session.updated_at`。
  - 新增 `list_sessions`、`get_session_detail`、`rename_session`、`delete_session`，全部严格校验 `user_id == actor_id` 且 `shop_id == current_shop_id`（他店或他人会话返回 `403 AGENT_SESSION_DENIED`，不存在返回 `404 AGENT_SESSION_NOT_FOUND`）。
- **API 路由**（`backend/app/api/agent.py`）：
  - `GET /api/shops/{shop_id}/agent/sessions`
  - `GET /api/shops/{shop_id}/agent/sessions/{session_id}`
  - `PATCH /api/shops/{shop_id}/agent/sessions/{session_id}`（挂 `reject_cross_origin`）
  - `DELETE /api/shops/{shop_id}/agent/sessions/{session_id}`（挂 `reject_cross_origin`，返回 `200 OK` JSON）
- **真实 Token 流式输出**（`graph.py` / `llm_gateway.py` / `research.py` / `api/agent.py`）：
  - `QueryContext` 新增可选 `on_delta` 回调；`synthesize_knowledge_answer` 与 `research._run_llm_tool_loop` 总结阶段在传入 `on_delta` 时调用 `client.astream(...)` 实时推送增量文本。
  - `stream_query_agent` 通过 `emitted_delta` 标记避免流式已推送后再次走 `_chunk_text` 重复吐字；同步 `/query` 接口保持 100% 向后兼容。

### 1.3 前端设计（`DESIGN.md` 对齐 & 桌面三视口兼容）
- **安全富文本组件**（`frontend/src/components/RichMessage.tsx`）：零第三方依赖、不使用 `dangerouslySetInnerHTML`，支持标题行、无序/有序列表、加粗与等宽行内代码标签。
- **历史会话抽屉与 URL 恢复**（`frontend/src/pages/agent/index.tsx`）：
  - 仅在用户点击「历史会话」打开 Ant Design `Drawer` 或 URL 明确带 `?session=<id>` 时才请求会话接口，不改变 `/` 首屏请求序列。
  - 升级为多轮 `turns` 对话流，支持在抽屉内切换、重命名、删除及新建会话，并同步 URL `?session=<id>`。
  - 在 `1440×900`、`1920×1080`、`2560×1440` 下严格保持零全局横向/纵向滚动条。

---

## 二、阶段 7B：「分析 → 行动」上下文联动与商品运营巡检/补货闭环

### 2.1 业务目标
1. 打通「只读经营分析 → 跨轮指代消解 / 卡片一键起草 → 预览 → 人工审批」链路。
2. 补齐蓝图 2.2 的「商品资料检查与补货建议」，提供独立 REST 接口、第 9 个 Agent 只读工具及「商品运营」第 4 个工作台 Tab。

### 2.2 架构设计
- **只读分析上下文与行动提示**（`schemas/agent.py` / `services/agent.py` / `agent/research.py`）：
  - `AnalyticsResearchReport` 新增 `action_hints: list[ResearchActionHint]`（`promotion` / `price_change` / `restock_view`）。
  - `agent_sessions.context_json["research_context"]` 记录当次分析真实命中的 `slowest_skus`、`top_selling_skus`、`low_stock_skus`、`referenced_skus`。
- **受控指代消解**（`agent/graph.py` / `agent/llm_gateway.py`）：
  - 当运营在分析后发送“给周转最慢的那个 SKU 做 8 折 3 天促销”等未显式写出编码的指令时，后端从同店同会话 `research_context` 确定性映射唯一目标 SKU；多目标模糊指代（如“那几个都打折”）或跨店指代一律拦截追问；命中后依然强制进入预览 → 确认 → 人工审批，并在回复中明示解析依据。
- **商品资料检查与补货建议**（`services/catalog.py` / `schemas/catalog.py` / `api/catalog.py` / `agent/tools.py`）：
  - 新增 `GET /api/shops/{shop_id}/catalog/health?days=7&safety_days=14`：检查毛利倒挂、低毛利风险（`<15%`）、库存记录缺失、下架仍有预占、名称/分类异常等，并基于统计窗口日均销量与安全库存天数计算预计可售天数（DOS）与建议补货件数。
  - 开放 `get_catalog_health_tool` 给只读研究工具箱。
- **前端联动**（`pages/agent/index.tsx` / `pages/catalog/index.tsx`）：
  - 分析卡片下方渲染行动胶囊按钮，点击可直接带入预览或跳转补货页；
  - 「商品运营」页新增「资料巡检与补货建议」Tab，支持一键跳转入库或带参前往 Agent 起草调价/促销。

---

## 三、质量门禁与交付标准

1. **自动化门禁**：后端 `ruff check`、`mypy`、`pytest`（含 7A 会话/真流式测试、7B 指代消解/安全拦截/商品巡检测试及 32+ 条黄金评测集）全绿；前端 `Vitest` 与 `tsc && vite build` 全绿。
2. **三视口浏览器验收**：在 `1440×900`、`1920×1080`、`2560×1440` 桌面视口实测无全局滚动条、无溢出与控制台运行期错误。
3. **验证报告归档**：分别输出 `docs/deliverables/stage7a-walkthrough.md` 与 `docs/deliverables/stage7b-walkthrough.md`。
