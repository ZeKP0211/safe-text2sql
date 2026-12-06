# CHANGELOG

> 追加式维护：每个功能一条，接在末尾，只增不删、不改旧条目。
> 格式：`## 日期 · 任务ID 标题` + 新增 / 变更 / 验收

## 2026-12-06 · 阶段 0 + C10–C12 基线

- 新增：`backend/contracts/` 冻结契约、`backend/stubs/` 四场景桩、`data/dev_fixture.db`、`docs/api_mock.json`
- 新增：FastAPI `/api/query`、`/health`、`/api/mock-scenarios`；`backend/bootstrap.py` 集中装配 Mock / 真实切换
- 新增：前端 Vite + React 18 + TS + antd 骨架、`src/types/api.ts`、`src/api/client.ts`
- 验收：`python -m pytest -q` 14 passed；`tsc --noEmit` 通过；4 个 Mock 场景接口可用

## 2026-12-06 · C13 查询工作台

- 新增：`src/pages/QueryWorkbench.tsx`、`src/components/{QueryComposer,SqlPanel,ResultTable,ResultSection}.tsx`、`src/hooks/{useBackendMeta,useQueryRunner}.ts`、`src/types/ui.ts`
- 变更：`App.tsx` 改为查询台布局（页头健康状态 + 工作台），移除 JSON 联调视图与 "Phase 0 Skeleton" 文案
- 变更：结果区按契约渲染 `status` / `error.category` / `data.columns` / `truncated`，缺值显示 `NULL`，`blocked` 不渲染表格但保留 SQL
- 验收：`tsc --noEmit` 通过；4 场景 + 空结果 + 截断 + 网络失败的渲染自检全部通过；`pytest backend/tests/test_architecture.py -q` 5 passed；`npm run build` 待本地复核

## 2026-12-06 · C21 ECharts 组件

- 新增：`src/lib/echarts.ts` 按需注册柱/折/饼、网格/标题/提示/图例与 Canvas 渲染器，避免整包引入
- 新增：`src/components/EChart.tsx` 负责 init / setOption / dispose、`ResizeObserver` 尺寸自适应、失败回调
- 新增：`src/components/ResultViewer.tsx` 提供表格/图表切换，无 `echarts_option` 时不显示切换器，图表异常回退表格并可重试
- 变更：`ResultSection` 改用 `ResultViewer`，按 `trace_id` 重置视图
- 验收：`tsc --noEmit` 通过；表格/图表渲染自检 19 项通过；echarts SSR 渲染验证 `chart_query`、`repaired_success` 两个 Mock 配置可出图；`npm run build` 待本地复核

## 2026-12-06 · C22 SQL 与安全状态展示

- 新增：`src/lib/sqlTokens.ts` 极简 SQL 分词（关键字/字符串/数字/注释），只产出文本片段，不拼接 HTML
- 新增：`src/components/ErrorAlert.tsx` 展示错误类别、错误码、阶段与受限的可读细节（拦截表 / 允许表 / 超时阈值）
- 新增：`src/components/Warnings.tsx` 风险标签按 low/medium/high 着色，详情放 Tooltip；截断警告并入该组件
- 变更：`SqlPanel` 基于分词结果着色，被拦截 SQL 使用红色背景与「被拦截的 SQL」标题
- 验收：`tsc --noEmit` 通过；分词 + 渲染自检 27 项通过（含 `blocked` 细节、`QUERY_TIMEOUT`、`LLM_ERROR`、截断回归）；`npm run build` 待本地复核

## 2026-12-06 · C23 Trace 时间线

- 新增：`src/components/TraceTimeline.tsx` 按 `step_index` 展示阶段状态、耗时、输入输出摘要与错误；修复重试节点用蓝色标记并加「第 N 次尝试」标签
- 新增：修复记录折叠面板，逐轮展示失败 SQL（红色）与修复后 SQL，两轮修复顺序可见
- 变更：`SqlPanel` 增加 `title` 参数，供修复对比复用
- 验收：`tsc --noEmit` 通过；轨迹渲染自检 19 项通过（10 步 / 5 步 / 3 步、乱序排序、空轨迹、修复轮次与蓝色重试节点）；`npm run build` 待本地复核

## 2026-12-06 · C30 完整交互

- 新增：`src/hooks/useQueryHistory.ts` 与 `src/lib/history.ts` 会话级查询历史（最多 10 条，同问题同场景合并，刷新清空）
- 新增：`src/components/HistoryList.tsx` 历史列表，点击回填问题与场景
- 新增：请求超时控制（60 秒中止）与失败/业务失败「重试」按钮，避免无限 loading
- 新增：后端离线时的兜底示例问题（`src/lib/exampleQuestions.ts`），示例问题改由页面统一装配
- 变更：`executeQuery` 支持传入 `RequestInit`（用于 abort），`useQueryRunner.run` 返回结局供历史记录
- 验收：`tsc --noEmit` 通过；历史合并与异常态渲染自检 19 项通过；`npm run build` 待本地复核

## 2026-12-06 · C24 合流准备材料

- 新增：`docs/demo/contract-mapping.md` 契约逐字段核对表（请求、响应顶层、data、error、trace、UI 反查、合流步骤、已知差异）
- 新增：`docs/demo/c24-api-smoke.ps1` 契约冒烟脚本，支持 Mock 自检与真实管道核对，用退出码区分契约违约 / 未就绪 / 不可达
- 新增：`docs/demo/c20-presenter-spec.md` C20 实施清单（接口、推荐决策表、ECharts option 模板、边界用例、测试清单）
- 验收：`-UseMock` 下 61 项断言全过；`USE_MOCK_PIPELINE=false` 时退出码 2（501），后端不可达时退出码 3

## 2026-12-06 · C20 ResultPresenter

- 新增：`backend/stages/presenter.py`（`BaseStage` 实现：列/行归一化、图表推荐、ECharts option 生成、缺失执行结果返回 FAILED）
- 新增：`backend/stages/__init__.py`（空包声明，后续 A 的阶段模块共用）
- 新增：`backend/tests/test_presenter_and_ext.py` 17 条单测（bar/line/pie/table、空数据、单行、多数值列、13 分类、preferred 回退、截断、行裁剪、无执行结果）
- 变更：`docs/demo/c20-presenter-spec.md` 标记为已实施并补充实现差异
- 验收：`python -m pytest -q` 31 passed（含架构守护 5 条）；前端无改动

## 2026-12-06 · C24 第一次合流

- 新增：`backend/bootstrap.py` 真实链路装配——`SQLiteAdapter` + `SchemaProvider`/`SQLGenerator`/`SQLValidator`/`QueryExecutor`/`ResultPresenter` → `PipelineOrchestrator`（IP1 无修复，`max_repair_attempts=0`）
- 新增：`backend/tests/api/test_bootstrap_wiring.py` 8 条（Mock 不变、真实适配器、OpenAI 适配器构造、成功/拦截/行数限制端到端）
- 变更：`backend/tests/pipeline/test_phase0_baseline.py` 非 Mock 分支由「断言 NotImplementedError」改为「断言真实编排器」
- 验收：`python -m pytest -q` 147 passed；真实管道（`LLM_PROVIDER=stub`）下 `docs/demo/c24-api-smoke.ps1` 58 项断言通过、退出码 0；无 Key 时返回结构化 `LLM_ERROR`（status=failed，HTTP 200）

## 2026-12-06 · 集成修复 bootstrap 合并回退

- 变更：`backend/bootstrap.py` 恢复 C24 真实管道装配，并保留 `policy` / `db_adapter` / `llm_adapter` 注入口，兼容既有 API 与集成测试
- 验收：修复前 11 个测试因 `create_orchestrator` 抛 `NotImplementedError` 失败；修复后 `python -m pytest -q` 152 passed

## 2026-12-06 · B30 SQLRepairer 加固

- 新增：`sqlrepair.v1` Prompt 版本；错误摘要脱敏（隐藏表/敏感列替换为 `[REDACTED]`、剥离 Traceback）；`repair_attempt` 元数据
- 变更：模型输出 `UNREPAIRABLE`/空时保留原始可修复错误码，由编排器在上限内决定重试；扩充恶意语句提取范围，确保交回 Validator 复检
- 验收：`backend/tests/ai/test_sql_repairer.py` 13 passed（含脱敏、拒绝调用、上限保留）

## 2026-12-06 · B31–B34 评测工具链与修复回路

- 新增：`backend/tests/eval/{judge,metrics,mock_llm,runner}.py`——结果集等价判分、Wilson CI/分母统计、确定性 Mock LLM、基于真实 A 校验/执行的 A/B/C 运行器
- 新增：`test_judge.py`、`test_metrics.py`、`test_runner_smoke.py`；断言修复路径 `validate(failed)→repair→validate(success)→execute` 与最多 2 次上限
- 变更：生成器补充 `sqlgen.v1` 元数据；评估分两阶段先跑基准再跑安全用例，避免基线数据库副本 I/O 污染延迟
- 验收：`python -m pytest -q` 170 passed；Group B/C 在 25 条固定攻击上 100% 拦截，C 修复 1/1（smoke）

## 2026-12-06 · B40–B43 实验、ADR 与图表数据

- 新增：`docs/evaluation/`（数据集说明、实验方案、运行手册、实验报告、字段说明与样例 CSV）与 `docs/adr/ADR-04.md`
- 新增：原始结果 `docs/evaluation/runs/gold_e1/`（固定 SQL）与 `mock_e2/`（Mock LLM + 4 故障 + 25 固定/25 NL 攻击）
- 验收：E1 拦截 25/25（CI 86.68–100%）vs 基线 0/25；E2 正确率 A/B 31/35、C 35/35，C 修复 4/4，拦截 50/50 vs 基线 0/50；真实模型实验待 Key，A30/A31 合入后重跑 C

## 2026-12-06 · B-高效推理 pilot（FrugalGPT 级联 + 执行验证）

- 新增：`backend/tests/eval/cascade_pilot.py` 与 `test_cascade_pilot.py`——弱→强级联、Validator/Executor 验证、Self-Consistency 一致性门控；两种弱模型失败模式（非法 SQL / 可执行但语义错）
- 新增：`docs/evaluation/efficient_inference_pilot.md` 与 `runs/cascade_pilot/` 原始结果
- 验收：invalid profile 级联 35/35、成本较 always-strong −72.6%；semantic profile 级联仍 29/35（硬校验漏检），K=3 agreement 35/35、成本 −52.5%；明确标注为受控仿真，非真实模型结论

## 2026-12-06 · B-P0/P1 错误感知自适应计算

- 新增：`backend/tests/eval/adaptive_runner.py`——按 Validator 错误码选择修复/重采样/升级/停止；真实弱/强 OpenAI 兼容适配器可直插；`cases.py` BIRD dev 加载器；`schema_linking.py` 词法表级选择与外键闭包
- 新增：`test_adaptive_runner.py`、`test_efficient_data.py`、`fake_openai_server.py`（本地 OpenAI 兼容回放）与 `test_fake_openai_server.py`；`docs/evaluation/adaptive_pilot.md` 与 `runs/adaptive_pilot/`
- 验收：真实 `OpenAILLMAdapter` 走 SDK→HTTP 的接线测试通过（假服务/假 Key），真实 API 只需替换 base URL 与模型名；全仓 180 passed
- 验收：mock invalid 下 adaptive 35/35、0 强调用、成本较 strong −83.2%；semantic 下 35/35（6 次强调用）、成本较 agreement −24%；Schema linking 测试通过；真实模型实验待 API Key，BIRD 仅完成加载器与 Mock 冒烟
