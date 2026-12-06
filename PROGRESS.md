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

- 现状：C00–C23 完成——查询工作台 + ECharts 表格/图表切换 + SQL 高亮与风险标签 + Trace 时间线与修复前后 SQL 对比，分支 `feat/c-23-trace-timeline`
- 下一步：C24 第一次合流（关 Mock，接 A 的编排器与 B 的真实生成）；等 A10–A13、B10–B14 与 C20 就绪

## C · 后端扩展

- 现状：C10/C11 完成（`/api/query`、`/health`、`/api/mock-scenarios`，`bootstrap.py` 装配 Mock/真实切换）
- 下一步：C20 ResultPresenter（第 2 周，含表头规范化与图表推荐）
