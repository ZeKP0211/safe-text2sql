# PROGRESS

> 覆盖式维护：每次功能完成后整份重写，不追加、不留历史，只写「现状 / 下一步」，全文 ≤ 40 行。
> 最后更新：2026-12-06

## A · 内核与安全

- 现状：合流点 1 完成（A10–A13、A20–A23：`SQLiteAdapter` 纵深只读/Authorizer/Progress Handler、`SQLValidator` SQLGlot 静态校验、`QueryExecutor` 风险控制、`PipelineOrchestrator`、架构守护 6 条）
- 下一步：A30 受控反馈修复状态机、A31 独立 `TraceRecorder`、A32 可靠性回归（第 3 周合流点 2）

## B · AI 与评测

- 现状：B30–B34 完成——修复器脱敏/重检、A/B/C 消融运行器（真实 A 校验/执行）、结果等价判分、指标与 Wilson CI、阶段级修复回路联调；E1（固定 SQL）与 E2（Mock LLM + 4 故障）已跑通，B/C 攻击拦截 25/25、50/50，C 修复 4/4；全仓 170 tests 通过
- 下一步：B40 真实模型 E2（需 `OPENAI_API_KEY`）；P0/P1 自适应运行器已就绪（`adaptive_runner.py`，支持 BIRD/schema linking/真实弱强模型），优先跑真实弱强 + BIRD 子集；A30/A31 合入后把 Group C 循环与 Trace 切换到编排器并重跑

## C · 前端

- 现状：合流点 1 完成（C12–C13、C21–C23、C30、C24 前端契约核对与超时重试/未知阶段兜底；`npm run typecheck` 与 `npm run build` 均已通过）
- 下一步：C33 第二次合流适配真实多轮修复与 Trace 展示

## C · 后端扩展

- 现状：C10/C11、C20、C24 完成——`bootstrap.py` 装配真实五阶段管道（IP1 无修复），真实管道 + StubLLM 冒烟 58 项通过
- 下一步：配置 `OPENAI_API_KEY` 后用真实模型回归；C31/C32 第二适配器（第 3 周）
