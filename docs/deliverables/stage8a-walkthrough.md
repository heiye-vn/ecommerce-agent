# 阶段 8A 交付验证报告（LangGraph Checkpointer + `interrupt()` 人机协同恢复 + State History）

> 验证日期：2026-12-01  
> 验证范围：阶段 8A 全部后端持久层、LangGraph Checkpointer、HITL 审批状态机、只读轨迹 API 与前端执行轨迹抽屉/自动恢复卡片。

---

## 1. 交付能力汇总

1. **PostgreSQL 异步 Checkpointer 持久化（Alembic `0012`）**
   - 在 `backend/app/models/agent.py` 新增 `LangGraphCheckpoint`（`langgraph_checkpoints`）、`LangGraphCheckpointWrite`（`langgraph_checkpoint_writes`）与 `AgentApprovalWorkflow`（`agent_approval_workflows`），并在 `backend/alembic/versions/0012_langgraph_checkpoints.py` 完成上下行迁移。
   - 在 `backend/app/agent/checkpointer.py` 实现基于现有 `SQLAlchemy + asyncpg` 会话工厂的 `PostgresCheckpointSaver(BaseCheckpointSaver[str])`，支持 `aget_tuple`、`alist`、`aput`、`aput_writes`（含 `__interrupt__` 等专用通道负索引 upsert）、`arename_thread` 与 `adelete_threads`，通过 `JsonPlusSerializer(allowed_msgpack_modules=...)` 显式放行项目 Schema 类型，零未注册类型告警。
2. **原生 `interrupt()` / `Command(resume=...)` 人机协同审批闭环**
   - 在 `backend/app/agent/hitl_approval.py` 实现 3 节点审批工作流状态机（`prepare_interrupt` → `await_human_approval` 调用原生 `interrupt()` 挂起 → `finalize_after_decision` 在人工裁决恢复后生成结构化汇总）。
   - 在 `backend/app/services/agent_workflows.py` 串联挂起与恢复生命周期：运营无论通过对话确认还是预览卡片提交（携带 `agent-session-{id}-...` 幂等键）均自动创建挂起断点；审批员在审批中心通过/驳回提交业务事务后，自动用 `Command(resume=...)` 唤醒图执行并将 `kind="approval_resumed"` 结构化汇报消息追加至原 `AgentSession`；待审批撤回同步置为 `cancelled`；删除会话连带清空关联 Checkpoint 记录。
3. **State History 可观测性与前端交互**
   - 新增只读端点 `GET /api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints`，同时返回主对话图与所有关联审批工作流的 `aget_state_history` 时间线。
   - 更新 `frontend/src/pages/agent/index.tsx` 与 `index.module.css`：
     - 支持恢复与渲染独立追加的 `approval_resumed` 助手消息及「审批结果自动恢复卡片」；
     - 顶部工具栏与审批卡片按需触发「执行轨迹」右侧抽屉（保持首屏进入零额外请求契约），展示「人机协同审批断点（interrupt）」与「主对话图状态快照（State History）」及人工刷新能力；
     - 历史会话抽屉支持显示「待审批恢复」徽标。

---

## 2. 自动化门禁实测结果

| 检查项 | 命令 | 结果 |
| --- | --- | --- |
| Alembic 迁移校验 | `cd backend && uv run alembic upgrade head && uv run alembic check` | 通过（`No new upgrade operations detected.`） |
| 后端 Lint | `cd backend && uv run ruff check app tests scripts` | 通过（0 错误） |
| 后端静态类型 | `cd backend && uv run mypy app scripts` | 通过（`107` 个源文件 0 错误） |
| 后端全量测试 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q` | 通过（`79 passed`，含新增 `test_stage8a_checkpoints_hitl.py` 3 项集成测试） |
| 前端单测与组件测试 | `cd frontend && npm test -- --run` | 通过（`15` 个测试文件、`51 passed`，含新增 `stage8a_checkpoints.test.tsx`） |
| 前端 TypeScript & 打包 | `cd frontend && npm run build` | 通过（`tsc && vite build` 零错误） |

---

## 3. 真实桌面浏览器三视口端到端实测

在本地真实全栈环境（后端 `127.0.0.1:7620` + 前端 `127.0.0.1:7630` + PostgreSQL 16 + Redis + RabbitMQ）完成完整角色闭环实测：
1. **运营提交与挂起（`ops.demo`）**：在 `/?session=16` 为 `SKU-001` 生成并提交促销方案（`APR-20261121-02` / `PRM-20261121-02`），「执行轨迹」抽屉实时呈现 `断点挂起待审批`（`shop-1-session-16-approval-2`，含 `Step 1 · loop · 中断挂起 → [await_human_approval]`）与主图 7 步 State History（`shop-1-session-16`）。
2. **审批通过自动唤醒（`approver.demo`）**：在 `/approvals/2` 填写审批意见并批准，入队 `JOB-20261121-02` 并唤醒挂起线程。
3. **运营回访验收（`ops.demo`）**：恢复 `/?session=16` 页面自动渲染「审批结果自动恢复卡片」（`审批通过已恢复`、`沙箱审批员`、`JOB-20261121-02`、`阶段8A实测通过`）；打开「执行轨迹」抽屉确认工作流已演进至 `审批通过已恢复` 并包含 `Step 2 · loop → [finalize_after_decision]` 与 `Step 3 · loop → 完成`。
4. **桌面三视口零溢出校验**：
   - 初始空会话与打开「执行轨迹」抽屉状态下，分别于 `1440x900`、`1920x1080`、`2560x1440` 实测：`scrollWidth <= innerWidth`（`hOverflow=false`），无意外全局纵向滚动条（`vGlobalScroll=false`）。
   - 最终恢复态与抽屉操作期间 Console Errors 为 `0`，业务请求无 4xx/5xx 失败。
