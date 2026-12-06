# PROGRESS

> 覆盖式维护：每次功能完成后整份重写，不追加、不留历史，只写「现状 / 下一步」，全文 ≤ 40 行。
> 最后更新：2026-12-06

## A · 内核与安全

- 现状：合流点 1 完成（A10–A13、A20–A23：`SQLiteAdapter` 纵深只读/Authorizer/Progress Handler、`SQLValidator` SQLGlot 静态校验、`QueryExecutor` 风险控制、`PipelineOrchestrator`、架构守护 6 条）
- 下一步：A30 受控反馈修复状态机、A31 独立 `TraceRecorder`、A32 可靠性回归（第 3 周合流点 2）

## B · AI 与评测

- 现状：合流点 1 完成（B10–B14、B20–B24：电商正式业务库 `ecommerce.db`、`OpenAILLMAdapter`、`SchemaProvider`、`SQLGenerator`、`SQLRepairer` 初版、35 题基准集与 25 条攻击集）
- 下一步：B30 修复 Prompt 调优、B31–B33 A/B/C 消融评测与指标统计、B34 第二次联调

## C · 前端

- 现状：合流点 1 完成（C12–C13、C21–C23、C30、C24 前端契约核对与超时重试/未知阶段兜底；`npm run typecheck` 与 `npm run build` 均已通过）
- 下一步：C33 第二次合流适配真实多轮修复与 Trace 展示

## C · 后端扩展

- 现状：合流点 1 完成（C10–C11、C20 `ResultPresenter`、C24 `backend/bootstrap.py` 真实 A+B+C 管道装配；全量 `pytest` 144 passed，真实管道 `c24-api-smoke.ps1` 58 项断言通过）
- 下一步：C31–C32 第二模型适配器与配置切换、C33 第二次合流接入真实修复回路
