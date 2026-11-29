# 阶段 5 架构深度分析第六节修复验证报告

依据深度架构分析报告第六节（改进优先级建议），已完成确认范围中的 **4 项高优先级架构加固**（`P0×3 + P1 可审批资源策略注册表`），未做数据库表结构变更与前端改动，所有后端静态检查与 68 个测试用例均已实测通过。

---

## 一、本次修复清单

### 1. [P0] Consumer 异常分类与消费循环防崩兜底
- **异常分级**（[consumer.py](../../backend/app/workers/consumer.py)）：
  - 新增 `classify_job_error(exc)`：将 `TransientJobError`、SQLAlchemy 连接/超时类异常（`OperationalError`、`InterfaceError`、`SQLAlchemyTimeoutError`、连接失效的 `DBAPIError`）及网络/系统级 `TimeoutError`、`ConnectionError`、`OSError` 判定为 `"transient"`，走指数退避重试直至达到 `max_attempts` 后进入 DLQ；
  - 将 `AppError` 与未预期的程序/业务异常判定为 `"non_retryable"`，立即调用 `record_job_dead_letter` 在独立事务中标记 `jobs.status='dead_lettered'`、记录 `job.dead_lettered` 审计日志并向运营/管理员发送通知，随后 `reject(requeue=False)` 送入 RabbitMQ DLQ。
- **二次故障与消费协程隔离**（[consumer.py](../../backend/app/workers/consumer.py)、[jobs.py](../../backend/app/services/jobs.py)）：
  - 在记录暂态失败遇到数据库断连时降级为 `nack(requeue=True)`，避免消息静默丢失；
  - 在 `record_job_transient_failure` 与新增的 `record_job_dead_letter` 中增加缺失 Job 保护和 `last_error` 长度截断；
  - 抽取 `consume_queue` 隔离单条毒消息异常（显式放行 `asyncio.CancelledError`），防止单条异常消息击穿 `asyncio.gather` 导致 Worker 进程退出。

### 2. [P0] 调价与促销全链路双向互斥
- **公共冲突查询**（[promotions.py](../../backend/app/services/promotions.py)）：新增 `find_blocking_promotions_for_sku`，查询同店同 SKU 处于 `scheduled` 或 `active` 状态的促销活动编号。
- **三点一致校验**（[price_change_preview.py](../../backend/app/services/price_change_preview.py)、[price_changes.py](../../backend/app/services/price_changes.py)）：
  - **Agent 预览拦截**：存在排期/生效中促销时直接返回 `price_change_blocked`，标明冲突促销编号；
  - **提交调价拦截**：`submit_price_change` 在 `Sku FOR UPDATE` 行锁下校验互斥，命中冲突抛出 `409 PRICE_CHANGE_PROMOTION_CONFLICT`；
  - **执行前二次复核**：`execute_approved_price_change` 在 `Sku FOR UPDATE` 行锁下复核同 SKU 是否在审批后新增了 `scheduled/active` 促销，若存在则标记调价单为 `failed` 并写入包含 `conflicting_promotions` 的审计日志，防止活动折扣基准失真。
- **无死锁并发控制**：调价执行（`PriceChangeRequest` → `Sku`）与促销排期（`Promotion` → `Sku`）不交叉锁对方主表，均在 `Sku FOR UPDATE` 处串行化，并发执行时必然仅一方成功、另一方复核失败。

### 3. [P0] 修复 Agent 槽位黏滞与中途取消机制
- **取消与调价确认短语**（[promotion_preview.py](../../backend/app/services/promotion_preview.py)）：
  - 扩充 `CONFIRM_PHRASE` 支持“调价”；
  - 新增 `CANCEL_FLOW_PHRASE` 与 `is_cancel_message`（支持“取消”“算了，先不做了”“换个问题”等）。
- **槽位跳出与意图回退**（[graph.py](../../backend/app/agent/graph.py)）：
  - 新增 `cancel_active_flow` 节点，支持任意追问或待确认流程下显式取消并清空会话 `context_json`；
  - 在 `route_entry` 中替换“无新实体即强行走 follow-up”的逻辑：引入 `QUESTION_OR_RULE_SIGNAL` 与分域槽位适配判定（`_matches_promotion_follow_up`、`_matches_refund_follow_up`、`_matches_price_change_follow_up`），追问中途出现规则问答、异常订单查询或跨领域咨询时自动回退至 `recognize` 正常路由。

### 4. [P1] 抽象 `ApprovableResource` 策略注册表
- **策略接口与注册表**（[approval_registry.py](../../backend/app/services/approval_registry.py)）：定义 `ApprovableResourceHandler` Protocol 及 `PromotionApprovalHandler`、`RefundApprovalHandler`、`PriceChangeApprovalHandler` 三个具体实现，集中封装快照元信息提取、资源摘要查询、审批锁行装载、状态流转校验、审计状态构造、决策通知、作业入队参数与执行分发。
- **消除重复模板代码**（[approvals.py](../../backend/app/services/approvals.py)、[jobs.py](../../backend/app/services/jobs.py)）：
  - 删除 `approvals.py` 中原三套 `_decide_*_approval`（统一归口至 `decide_approval`）；
  - 删除 `jobs.py` 中原三套 `_run_*_job`（统一归口至 `run_loaded_job`）；
  - 保持对外 HTTP Schema、错误码、审计日志结构与通知文案完全一致。

---

## 二、测试与静态检查验证结果

| 检查项 | 执行命令 | 实测结果 |
| --- | --- | --- |
| 后端风格检查 | `cd backend && uv run ruff check app tests scripts` | **All checks passed!** |
| 后端静态类型检查 | `cd backend && uv run mypy app` | **Success: no issues found in 83 source files** |
| 后端全量测试套件 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest` | **68 passed, 17 warnings in 46.27s**（覆盖全部已有 51 个用例及本次新增的 17 个单元/集成/Agent 用例；17 条 warning 来自第三方 `langsmith` 的 `asyncio.iscoroutinefunction` 弃用提示） |

### 新增与适配测试清单
- [test_hardening.py](../../backend/tests/unit/test_hardening.py)（15 个单元测试）：覆盖 `classify_job_error`、不可重试异常直接进 DLQ、记录暂态失败时 DB 断连降级 `nack(requeue=True)`、`consume_queue` 毒消息隔离与 `CancelledError` 传播、槽位取消/话题跳出路由判定，以及 `APPROVABLE_RESOURCE_REGISTRY` 注册完整性校验。
- [test_stage3_reliability.py](../../backend/tests/integration/test_stage3_reliability.py)（新增 1 个真实 PostgreSQL + RabbitMQ 集成测试）：验证 `OperationalError` 走 3 次重试进 DLQ，不可重试 `RuntimeError` 第 1 次即标记 `dead_lettered`（`attempts=1`）、写审计日志并投递 RabbitMQ DLQ。
- [test_stage5a_price_analytics.py](../../backend/tests/integration/test_stage5a_price_analytics.py)：原价漂移用例适配为无活跃促销的 `SKU-002`；新增 `SKU-011` 促销冲突提交拦截（`409 PRICE_CHANGE_PROMOTION_CONFLICT`）、调价审批后排期促销导致执行复核失败（`failed` 不可重试），以及 `asyncio.gather` 并发促销排期与调价执行互斥校验。
- [test_agent_slot_escape.py](../../backend/tests/agent/test_agent_slot_escape.py)（1 个端到端会话测试）：验证促销追问途中跳转 `knowledge_qa` 获取 `DOC-003` 引用、调价追问中“取消”清空 `context_json` 后确认不误提交，以及 `SKU-011` 调价预览命中 `PRM-20261119-01` 被拦截。

---

## 三、顺延至下一阶段的事项（已按范围确认保留至阶段 6 / 后续迭代）

1. **[P1]** Agent 升级为“只读工具自主调用 + 多步编排”（开放经营分析、活动复盘、库存周转等只读工具）及阶段 6 Agent 评测集。
2. **[P1]** 风险分级审批与审批超时/自动过期机制。
3. **[P2]** 按商品行退款 + 退货入库流水；库存预占与订单关联。
4. **[P2]** 接入 LangSmith / OpenTelemetry 全链路 Trace。
5. **[P2]** SSE 流式输出；沙箱时钟支持“推进时间”。
