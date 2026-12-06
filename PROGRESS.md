# PROGRESS

> 覆盖式维护：每次功能完成后整份重写，不追加、不留历史，只写「现状 / 下一步」，全文 ≤ 40 行。
> 最后更新：2026-12-06

## A · 内核与安全

- 现状：阶段 0 完成（`backend/contracts/` 契约、`backend/config/` 策略、架构守护测试 5 条）
- 下一步：SQLiteAdapter、PipelineOrchestrator、QueryExecutor（A10–A13）

## B · AI 与评测

- 现状：阶段 0 完成（LLM I/O 规范、业务库 ER 草稿与白名单规则）
- 下一步：业务库、OpenAI 适配器、SchemaProvider、SQLGenerator（B10–B14）

## C · 前端

- 现状：C00–C13 完成——查询工作台可展示 4 个 Mock 场景（输入 / 示例 / 加载 / SQL / 表格 / 失败 / 空态 / 截断），分支 `feat/c-13-query-workbench`
- 下一步：C21 ECharts 组件（表格与图表切换）；`truncated`、空结果分支待 C24 接真实管道后回归

## C · 后端扩展

- 现状：C10/C11 完成（`/api/query`、`/health`、`/api/mock-scenarios`，`bootstrap.py` 装配 Mock/真实切换）
- 下一步：C20 ResultPresenter（第 2 周，含表头规范化与图表推荐）
