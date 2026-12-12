# C24 契约映射核对表

依据：

- 冻结契约：[models.py](../../backend/contracts/models.py)、[errors.py](../../backend/contracts/errors.py)
- Mock 样例：[api_mock.json](../api_mock.json)
- 前端消费点：[ResultSection.tsx](../../frontend/src/components/ResultSection.tsx)、[ErrorAlert.tsx](../../frontend/src/components/ErrorAlert.tsx)、[Warnings.tsx](../../frontend/src/components/Warnings.tsx)、[ResultViewer.tsx](../../frontend/src/components/ResultViewer.tsx)、[ResultTable.tsx](../../frontend/src/components/ResultTable.tsx)、[PipelineFlow.tsx](../../frontend/src/components/PipelineFlow.tsx)、[SqlPanel.tsx](../../frontend/src/components/SqlPanel.tsx)

用法：C24 接入真实管道后，逐行核对「前端假设」是否成立；任何一行不成立，先判断是前端改还是后端改，不要静默兜底。

## 1. 请求字段（前端 → 后端）

| 字段 | 契约 | 前端实际发送 | 真实管道要注意 |
|---|---|---|---|
| `question` | `1..1000` 字符 | `trim()` 后非空才提交；`maxLength=1000` | 中文、引号、换行原样透传；不要二次编码 |
| `dialect` | 默认 `sqlite` | 固定 `"sqlite"` | A 的执行器与 B 的生成器须接受该值 |
| `max_rows` | `1..1000`，默认 100 | 固定 `100` | 与 `settings.max_rows` 一致，超出应自行截断 |
| `preferred_chart` | `table/bar/line/pie` 或 null | 不传（null） | C20 presenter 可忽略 |
| `mock_scenario` | 仅 Mock 模式的场景名 | 点击示例时传场景名，否则 null | **真实编排器必须忽略该字段，而不是 422 拒绝** |
| `model_tier` | `default` / `weak` / `strong` / `auto`，可选 | 顶部“模型”分段选择器；默认 `auto` | `weak`=DeepSeek；`strong`=Qwen4-Max + thinking；`auto` 先跑弱模型，覆盖率/形状检查失败才升级 |

## 2. 响应顶层

| 字段 | 前端消费点 | 可空 | 核对点 |
|---|---|---|---|
| `trace_id` | 结果区 Tag、`ResultViewer` 的 key（换查询重置视图） | 否 | 真实管道每次请求应唯一；Mock 是固定值 |
| `status` | 状态 Tag 文案与颜色 | 否 | 只有三个取值；**不要用 HTTP 码判断业务结果** |
| `question` | 未展示 | 否 | 应与请求一致（不一致说明后端改写了问题） |
| `dialect` | 未展示 | 否 | 应为 `sqlite` |
| `sql` | `SqlPanel` | 是 | `failed` 且生成阶段失败时可能为 null；`blocked` 时应保留被拦截 SQL |
| `data` | `ResultViewer` | 是 | 仅 `success` 非空；`blocked` / `failed` 必须为 null |
| `error` | `ErrorAlert` | 是 | `blocked` / `failed` 必有；`success` 应为 null |
| `risk_warnings` | `Warnings` | 否（可为空数组） | 空数组时前端整行隐藏 |
| `repair_count` | 结果区概览「修复 N 次」 | 否 | 应等于 `repair_history.length` |
| `repair_history` | `PipelineFlow` 折叠区 | 否（可为空数组） | `attempt` 从 1 递增；失败 SQL 与修复 SQL 都要有 |
| `total_duration_ms` | 结果区概览「耗时 N ms」 | 否 | float；真实值可能 <1 ms |
| `token_usage` | 未展示 | 否 | 无 LLM 参与时应为 0，不得为 null |
| `trace` | `PipelineFlow` 横向阶段流 | 否（应非空） | 按 `step_index` 升序；见第 5 节 |
| `routed_tier` | 自动路由徽标 | 是 | 仅 `model_tier=auto` 时返回 `weak` / `strong` |
| `route_reason` | 自动路由徽标 Tooltip | 是 | 例如“部门覆盖不完整：3/4” |

## 3. `data`（PresentationResult）

| 字段 | 前端消费点 | 核对点 |
|---|---|---|
| `columns` | `ResultTable` 列序 + 列名、`ResultViewer` 判定 | **列序唯一可信来源**；前端不会用 `Object.keys(rows[0])` |
| `column_types` | 未消费（C21 起未使用） | 可忽略；如需展示类型需另开任务 |
| `rows` | `ResultTable` 单元格 | 每行应覆盖 `columns` 的键；缺键前端显示 `NULL`，但属于后端缺陷 |
| `row_count` | Tag「N 行」 | 前端假设 `row_count === rows.length`；截断时若语义不同需在 C24 明确 |
| `truncated` | `Warnings` 黄色提示 | `true` 时必须提示，前端已实现 |
| `recommended_chart` | `ResultViewer` 默认视图判定 | 与 `chart_config.chart_type` 一致 |
| `chart_config` | `ResultViewer` / `EChart` | `table` 类型时允许为 null 或 `echarts_option=null`；其他类型必须给 option |
| `chart_config.echarts_option` | `EChart` 直接 `setOption` | 结构须能被 echarts 渲染（`title`/`xAxis`/`series` 等）；Mock 样例已验证可出图 |
| `chart_config.reason` | 结果区「推荐展示：…（原因）」 | 可为空字符串 |

## 4. `error`（StructuredError）

| 字段 | 前端消费点 | 核对点 |
|---|---|---|
| `code` | `ErrorAlert` Tag + 原文 | 必须在冻结枚举内；前端不做映射表，原样显示 |
| `message` | Alert 标题 | 面向用户的完整句子；不要塞堆栈 |
| `stage` | `ErrorAlert` Tag | 应为 6 个阶段之一 |
| `category` | Alert 类型（error/warning）+ 中文 Tag | **由 `code` 推导**（[errors.py](../../backend/contracts/errors.py#L67-L90)），前端不自行推断 |
| `is_repairable` | 未单独展示（类别已表达） | 应与 `category == repairable` 一致 |
| `details` | `ErrorAlert` 最多 6 行 | 只渲染 `string`/`number`/`boolean`/`string[]`；`blocked_tables`、`allowed_tables` 有中文标签，其余键名原样显示 |

## 5. `trace[]`（TraceEvent）

| 字段 | 前端消费点 | 核对点 |
|---|---|---|
| `step_index` | 步序 `#N`、排序 | 从 1 开始、连续；前端会重新排序，乱序不会出错 |
| `stage` | 阶段中文名 | 冻结枚举；**前端缺未知值的兜底文案**（新阶段会显示空白，见第 8 节） |
| `status` | 状态 Tag | `success/failed/blocked/skipped` |
| `attempt` | 蓝色节点 + 「第 N 次尝试」 | 首次为 0；修复轮次从 1 开始 |
| `started_at` | 未展示 | ISO 字符串；不参与排序（以 `step_index` 为准） |
| `duration_ms` | `N ms` | float，非负 |
| `input_summary` / `output_summary` | 12px 次要文本 | 单行摘要；过长会撑高，建议后端裁剪 |
| `error` | 错误码 + 消息 | 阶段失败时应有 |
| `metadata` | 阶段详情里的模型信息与原文 | 自由 dict，key 约定见 5.1 |

### 5.1 `metadata` 约定（自由 dict，按 key 约定）

`metadata` 在契约里是 `dict[str, Any]`，由各阶段自行填写；前端按下列 key 消费，新增 key 请同步补进这张表。

| key | 出现阶段 | 类型 | 前端用途 |
|---|---|---|---|
| `provider` / `model` | 生成、修复 | string | 阶段详情脚注 |
| `latency_ms` | 生成、修复 | number | 阶段详情脚注 |
| `total_tokens` | 生成、修复 | number | 阶段详情脚注 |
| `prompt_version` | 生成、修复 | string | 阶段详情脚注 |
| `attempt` | 修复 | number | 与 `repair_history[].attempt` 对齐 |
| `raw_output` | 生成、修复 | string（可选） | **模型原始返回**，详情按纯文本展示；缺失时显示「本次未采集」 |
| `dialect` / `allowed_tables` | Schema 加载 | string / string[] | 暂未展示 |
| `referenced_tables` | 校验 | string[] | 暂未展示 |
| `risk_warning_codes` | 执行 | string[] | 暂未展示 |
| `row_count` / `truncated` | 呈现 | number / boolean | 暂未展示 |

`raw_output` 由 `generator.py` / `repairer.py` 写入 `StageResult.metadata`，经编排层原样进入 `trace[]`，因此：只要模型返回了文本，成功和失败分支都必须写入（失败时原文是唯一证据）；网络/适配器异常没有返回文本时省略，前端显示「本次未采集」。值不加工（保留围栏与解释文字）；前端只读不改，按文本节点渲染，不做 HTML 解析。

## 6. UI 区块 → 字段反向索引

| UI 区块 | 依赖字段 |
|---|---|
| 页头模式徽标 | `GET /health` 的 `use_mock_pipeline` |
| 状态行 | `status`、`data.row_count`、`total_duration_ms`、`repair_count`、`trace_id` |
| 错误提示 | `error.*` |
| 风险与截断 | `risk_warnings[]`、`data.truncated` |
| SQL 面板 | `sql`、`status`（blocked 时红色） |
| 结果视图 | `data.columns/rows/row_count/truncated/chart_config` |
| 推荐展示文案 | `data.chart_config.chart_type/reason` |
| 执行轨迹 | `trace[]`（含 `metadata.raw_output`）、`repair_history[]` |
| 查询历史 | `GET /api/history` 摘要（`id`/`question`/`status`/`created_at`）+ `GET /api/history/{id}` 完整快照；接口不可用时降级为本地状态 |

## 7. 合流当天核对步骤

- [ ] `GET /health` 返回 `use_mock_pipeline=false`
- [ ] `POST /api/query` 返回 200（非 Mock 模式需配置 `OPENAI_API_KEY` / `LLM_MODEL` / `DB_PATH`；若返回 501 说明 composition root 未装配）
- [ ] 普通查询：`success`、有 `data`、列序与 SQL 一致
- [ ] JOIN 查询：多表结果正常、无重复列名导致的覆盖
- [ ] 聚合查询：数值列在表格中右对齐前的原始值可读（前端不做本地化）
- [ ] 安全拦截：`blocked`、`data=null`、`error.category=security_violation`、SQL 仍展示、无表格
- [ ] 修复路径：`repair_history` 两轮、`sql_repairer` 后紧跟 `sql_validator`、最终 SQL 为修复后版本
- [ ] 历史：`GET /api/history` 有当次记录，`GET /api/history/{id}` 快照可重渲染（表格/SQL/Trace）
- [ ] 空结果：`success` + `rows=[]` → Empty 文案
- [ ] 截断：`truncated=true` → 黄色提示（真实管道需构造小 `max_rows` 才可触发）
- [ ] `pwsh -File docs/demo/c24-api-smoke.ps1` 退出码 0

## 8. 已知差异与合流风险

| 风险 | 说明 | 处理 |
|---|---|---|
| Mock 与真实 `trace` 规模不同 | Mock 是手写 5–10 步；真实由 TraceRecorder 生成，可能出现 `skipped` | 前端已支持 `skipped`；顺序仍以 `step_index` 为准 |
| 未知 `stage` 值 | `STAGE_LABELS[event.stage]` 无运行期兜底，新阶段会渲染空白 | 合流前补一行兜底（`?? event.stage`） |
| `chart_config` 结构差异 | Mock 的 `echarts_option` 是手写；真实由 C20 生成 | 用 [c20-presenter-spec.md](c20-presenter-spec.md) 对齐；前端只透传 |
| `row_count` 语义 | 截断时是「返回行数」还是「总行数」契约未写明 | C24 与 A/B 当面确认，必要时改前端 Tag 文案 |
| `token_usage` 全 0 | 无模型调用时为 0 | 前端未展示，不影响 |
| `trace_id` 固定 | Mock 固定，`ResultViewer` 的 key 依赖它重置视图 | 真实唯一即可；若重复，图表视图不会重置 |
| `metadata` 未消费 | 前端没有读取任何 `metadata` | C22/C23 之外暂不核对 |
| 历史接口无鉴权 | 能访问后端端口的人都能读列表、看详情、清空历史 | 课程单机范围接受，已列入 [c30-history-api.md](c30-history-api.md) 的已知限制 |

## 9. 前端硬编码假设清单（合流时逐条确认）

1. 列只按 `data.columns` 渲染，行里多余的键忽略。
2. `null`/缺键显示灰色 `NULL`，不做空串替换。
3. `blocked` 时 `data` 为 null，且不渲染表格。
4. `failed` 一定有 `error`；`success` 一定没有 `error`。
5. 每个 `sql_repairer` 后紧跟 `sql_validator`（时间线只展示，不校验）。
6. `repair_history[].attempt` 从 1 连续递增。
7. 图表只在 `echarts_option` 非 null 时显示切换器。
8. 业务结果只看 `status`，HTTP 2xx 且 `status=blocked` 仍是正常响应。
