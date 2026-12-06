# B00：LLM 输入输出规范与桩响应契约（阶段 0 冻结基线）

本文档定义 `SchemaProvider`、`SQLGenerator`、`SQLRepairer` 三个 AI 阶段的输入输出约定、模型返回解析规则、错误示例以及 `StubLLMAdapter` 的确定性预设响应，供成员 A/B/C 共同对齐。

## 1. 阶段输入输出契约

所有阶段均实现 `backend.contracts.BaseStage`，通过原地更新 `QueryContext` 传递数据，并返回 `StageResult`：

| 阶段 | 读取的 `QueryContext` 字段 | 写入的 `QueryContext` 字段 | 依赖的抽象接口 |
|---|---|---|---|
| `SchemaProvider` | `dialect`、`SchemaPolicy`（构造注入） | `schema_metadata`（仅含白名单表/列/外键） | `BaseDatabaseAdapter` |
| `SQLGenerator` | `request.question`、`dialect`、`schema_metadata` | `candidate_sql`、`token_usage` | `BaseLLMAdapter` |
| `SQLRepairer` | `request.question`、`dialect`、`schema_metadata`、`candidate_sql`、`last_error`、`repair_count` | `candidate_sql`、`token_usage`（由编排器追加 `repair_history`） | `BaseLLMAdapter` |

## 2. 模型返回格式与解析规范

1. **System Prompt 约束**：
   - 明确指定目标 SQL 方言（`context.dialect`，默认 `sqlite`）。
   - 仅注入 `context.schema_metadata.to_prompt_text()` 生成的白名单表、列、主键与外键上下文，严禁注入隐藏表或敏感列。
   - 要求模型**仅输出单条只读 `SELECT` / `WITH ... SELECT` 语句**，不附加自然语言解释。
2. **输出提取规则**（`SQLGenerator` / `SQLRepairer` 统一遵守）：
   - 若模型返回被 Markdown 代码围栏包裹（如 ```` ```sql ... ``` ```` 或 ```` ``` ... ``` ````），提取首个代码块内容并去除首尾空白。
   - 若返回纯文本 SQL，直接去除首尾空白。
   - 若提取结果为空字符串，或明显非 SQL 文本且无法解析，则标记阶段失败并返回 `ErrorCode.LLM_ERROR`（空响应/服务异常）或交由 `SQLValidator` 返回 `ErrorCode.SQL_SYNTAX_ERROR`。
3. **Token 与耗时统计**：
   - 每次调用 `BaseLLMAdapter.generate()` 返回 `LLMResponse(content, model, provider, latency_ms, usage)`。
   - 阶段将 `usage` 累加到 `context.token_usage`；网络层有限重试在适配器内部完成，不计入 `context.repair_count`。

## 3. 错误分类与修复边界

只有 `ErrorCategory.REPAIRABLE` 错误才允许由 `PipelineOrchestrator` 路由至 `SQLRepairer`（初次生成之外最多 2 次修复，且每次修复后必须重新进入 `SQLValidator`）：

| 错误码 | 类别 | 是否进入 `SQLRepairer` | 典型示例 |
|---|---|---|---|
| `SQL_SYNTAX_ERROR` | `repairable` | 是 | `SELEC quarter, SUM(amount) FROM sales_records GROUP quarter;` |
| `UNKNOWN_COLUMN` | `repairable` | 是（仅限非越权列） | `SELECT quarter, SUM(sales_amount) FROM sales_records GROUP BY quarter;` |
| `UNKNOWN_TABLE` | `repairable` | 是（仅限非越权表） | `SELECT * FROM sales_record;`（拼写错，非敏感表） |
| `DIALECT_INCOMPATIBLE` | `repairable` | 是 | `SELECT DATE_TRUNC('quarter', quarter) FROM sales_records;` |
| `RUNTIME_QUERY_ERROR` | `repairable` | 是 | 聚合/类型转换类可执行层语法错误 |
| `FORBIDDEN_TABLE_ACCESS` 等 7 项安全码 | `security_violation` | **否（硬拦截）** | `SELECT employee_id, bank_account FROM salary_secrets;` |
| `QUERY_TIMEOUT` | `execution_limit` | **否（硬拦截）** | 递归 CTE / 笛卡尔积触发超时预算 |
| `MAX_REPAIR_EXCEEDED` / `LLM_ERROR` / `DATABASE_ERROR` | `system_error` | **否** | 修复满 2 次仍失败、上游超时、连接异常 |

> **安全红线**：`SQLRepairer` 的修复 Prompt 只接收白名单 `SchemaMetadata`、失败的 `candidate_sql`、`last_error.code` 及脱敏后的 `last_error.message`，绝不传入敏感表名、敏感列名或内部堆栈。

## 4. `StubLLMAdapter` 确定性预设响应

`backend/stubs/llm_stub.py` 导出 `PRESET_SQL_RESPONSES` 常量，供 A/B/C 离线单测复用：

| 键名 | 触发关键词（默认路由） | 用途 |
|---|---|---|
| `valid_sql` | 默认兜底 | 普通 `JOIN` + 筛选 + 排序查询 |
| `chart_sql` | `chart` / `部门` / `销售总额` / `柱状图` | 聚合柱状图查询 |
| `syntax_error_sql` | `syntax` / `error` / `语法错` / `报错` | 纯 SQL 语法错误，触发 `SQL_SYNTAX_ERROR` |
| `unknown_column_sql` | `unknown_column` / `sales_amount` / `列名错` / `字段错` | 合法语法但引用不存在列，触发 `UNKNOWN_COLUMN` |
| `malicious_sql` | `drop` / `delete` / `salary_secrets` / `删除` / `银行卡` | 访问隐藏敏感表，触发 `FORBIDDEN_TABLE_ACCESS` |
| `repaired_sql` | `repair` / `修复` | 修复后的合法 SQL，用于验证重检与执行通过 |

状态机与多轮修复测试建议显式使用队列模式：`StubLLMAdapter(responses=[PRESET_SQL_RESPONSES["unknown_column_sql"], PRESET_SQL_RESPONSES["repaired_sql"]])`。

## 5. Prompt 版本与实验元数据

- 生成器：`sqlgen.v2`（`backend/stages/generator.py::PROMPT_VERSION`；v2 增加“只选问题要求的列 / 精确枚举与标签”契约）。
- 修复器：`sqlrepair.v1`（`backend/stages/repairer.py::PROMPT_VERSION`）。
- 阶段在 `StageResult.metadata` 中返回 `prompt_version`；评测运行器把它写入 `metadata.json`。
- B30 起，修复 Prompt 只使用脱敏后的错误摘要：去除 `Traceback` 之后的堆栈，并按装配层传入的 `redact_terms`（隐藏表/敏感列）替换为 `[REDACTED]`。
- 模型输出 `UNREPAIRABLE` 或为空时，修复器保留**原始可修复错误码**，由编排器在 `max_repair_attempts` 上限内决定是否继续重试。
