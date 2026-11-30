# 阶段 7B 交付与验收报告：「分析 → 行动」上下文联动与商品资料巡检/补货建议

> 执行范围：按 [stage7-implementation-plan.md](stage7-implementation-plan.md) 完成 **阶段 7B**（阶段 7 收官交付），涵盖商品资料完整性巡检与安全库存补货建议 API、第 9 个 Agent 只读工具、分析上下文持久化与跨轮受控指代消解、分析卡片快捷行动联动、商品运营第 4 个工作台 Tab 及 36 条黄金评测集回归。

---

## 一、交付清单与核心工程能力

### 1. 商品资料完整性巡检与基于日均销量/安全库存的补货建议
- **Schema 与确定性服务**：[schemas/catalog.py](../../backend/app/schemas/catalog.py)、[services/catalog.py](../../backend/app/services/catalog.py)
  - `get_catalog_health_and_replenishment` 在统一交易窗口口径下巡检毛利倒挂（`negative_margin`）、低毛利风险（`low_margin < 15%`）、非正数价格/成本（`invalid_price_or_cost`）、在售缺失库存快照（`missing_inventory`）、下架仍有预占（`inactive_with_reserved`）及基础资料缺失（`missing_metadata`）；
  - 按统计窗口支付件数计算日均销量（`daily_sales`）、预计可售天数（`days_of_supply`）与建议补货件数（`max(0, ceil(daily_sales * safety_days) - available_qty)` 并兼顾 `LOW_STOCK_THRESHOLD = 30` 预警线），区分 `urgent` / `recommended` / `healthy` 优先级。
- **REST 接口**：[api/catalog.py](../../backend/app/api/catalog.py) 新增 `GET /api/shops/{shop_id}/catalog/health?days=7&safety_days=14`（受 `AuthorizedShop` 店铺隔离与动态 `BusinessClock` 驱动）。

### 2. Agent 第 9 个只读工具、上下文持久化与受控跨轮指代消解
- **第 9 个只读工具**：[agent/tools.py](../../backend/app/agent/tools.py) 新增 `get_catalog_health_tool`；[agent/research.py](../../backend/app/agent/research.py) 接入 `call_catalog_health`、`_HEALTH_SIGNAL` 识别及 `build_report` 确定性提炼 `ResearchContext` 与 `action_hints`（`promotion` / `price_change` / `restock_view`）。
- **上下文持久化**：[schemas/agent.py](../../backend/app/schemas/agent.py)、[services/agent.py](../../backend/app/services/agent.py)、[api/agent.py](../../backend/app/api/agent.py) 在 `agent_sessions.context_json["research_context"]` 持久化同店只读分析涉及的 `slowest_skus`、`top_selling_skus`、`low_stock_skus`、`issue_skus` 与 `referenced_skus`。
- **受控跨轮指代消解与安全红线**：[agent/llm_gateway.py](../../backend/app/agent/llm_gateway.py)、[agent/graph.py](../../backend/app/agent/graph.py)
  - `_resolve_referenced_sku` 仅从同店同会话后端保存的 `research_context` 确定性映射唯一目标 SKU（如“周转最慢的那个商品”→ `slowest_skus[0]`、“毛利倒挂异常的商品”→ `issue_skus[0]`），回复中显式说明锁定依据并强制进入既有预览 → 确认 → 人工审批链路；
  - 批量指代词（如“那几个/一起/批量”）直接返回 `unsupported` 拦截；多候选模糊指代返回 `clarify` 追问；跨店铺会话严格隔离不复用指代上下文。

### 3. 前端分析行动联动与「商品运营」第 4 个工作台 Tab
- **Agent 对话联动**：[pages/agent/index.tsx](../../frontend/src/pages/agent/index.tsx) & [index.module.css](../../frontend/src/pages/agent/index.module.css) 在「多步只读分析」卡片下方渲染「快捷行动草案」胶囊按钮（点击即带入预览指令）与补货直达链接，并在欢迎示例区新增「商品资料巡检与补货建议」。
- **商品运营第 4 个工作台 Tab**：[api/queries.ts](../../frontend/src/api/queries.ts)、[pages/catalog/index.tsx](../../frontend/src/pages/catalog/index.tsx) & [index.module.css](../../frontend/src/pages/catalog/index.module.css) 新增 `CatalogHealthWorkspace`（「资料巡检与补货建议」，支持 `/catalog?tab=health`），提供窗口/安全库存切换、4 张指标卡、资料巡检表与补货建议表，并支持一键切入「库存与流水」或「调价记录」锁定目标 SKU。

---

## 二、自动化质量门禁实测结果

| 检查项 | 命令 | 实测结果 |
| --- | --- | --- |
| 后端代码规范 | `cd backend && uv run ruff check app tests scripts` | `All checks passed!`（0 错误） |
| 后端类型检查 | `cd backend && uv run mypy app scripts` | `Success: no issues found in 104 source files` |
| 后端全量测试 | `cd backend && TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q` | **`76 passed`**（含扩充至 36 条黄金评测集 [cases.json](../../backend/tests/agent/eval/cases.json) 与新增 [test_stage7b_action_and_health.py](../../backend/tests/integration/test_stage7b_action_and_health.py) 2 项集成测试） |
| 前端全量测试 | `cd frontend && npm test -- --run` | **14 个测试文件、50/50 用例全绿**（含新增 [stage7b_action_and_health.test.tsx](../../frontend/tests/stage7b_action_and_health.test.tsx) 2 项） |
| 前端生产构建 | `cd frontend && npm run build` | `tsc && vite build` 成功（零报错） |

---

## 三、桌面端三视口浏览器实测结果

在本地全栈服务（`http://localhost:7630/`，`ops.demo` 登录「轻食旗舰店」）完成实测：

1. **「分析 → 行动」与跨轮指代实测**：
   - 在 `/` 执行周转与热销分析后，卡片呈现「快捷行动草案」胶囊按钮（`起草 SKU-011 促销预览`、`评估 SKU-011 调价`、`前往 SKU-005 库存补货`），点击 `起草 SKU-011 促销预览` 成功进入补齐开始日期流程；
   - 新建会话先查周转、再追问「给周转最慢的那个商品做 8 折、持续 3 天的促销，11 月 26 日开始」，后端回复 `已根据上轮库存周转分析锁定 SKU-011` 并输出完整「促销执行方案」预览卡片（¥63.20、0 冲突、未跳过审批）。
2. **「资料巡检与补货建议」Tab 实测**：
   - 访问 `/catalog?tab=health`，正确呈现 4 张汇总指标卡（在售 5 / 总计 6 SKU、异常 0、紧急补货 1 个、建议补货 66 件）及明细表；
   - 将「安全库存天数」切换为 30 天后，接口重新拉取并同步刷新为总建议补货 `558` 件（SKU-005 升至 `+162 件`）；点击「去入库」顺利切换至「库存与流水」并自动选中 `SKU-005`。
3. **三视口尺寸与控制台/网络检查**：

| 页面与状态 | `1440×900` | `1920×1080` | `2560×1440` | 控制台 / 网络 |
| --- | --- | --- | --- | --- |
| `/`（含行动按钮分析卡） | `1440×900`，零全局横/纵滚动 | `1920×1080`，零全局横/纵滚动 | `2560×1440`，零全局横/纵滚动 | 无运行期 JS 报错，无 4xx/5xx 失败 |
| `/catalog?tab=health` | `1440×900`（表格宽 `1114 ≤ 1180`），零横向溢出 | `1920×1080`（表格宽 `1594 ≤ 1660`），零横向溢出 | `2560×1440`（表格宽 `2234 ≤ 2300`），零横向溢出 | 同上 |
