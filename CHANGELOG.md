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


## 2026-12-06 · A30–A32 受控修复状态机、TraceRecorder 与可靠性回归（合流点 2）

- 新增：`backend/observability/trace_recorder.py` 与 `backend/observability/__init__.py`（`TraceRecorder` 实现 `BaseTraceRecorder`，支持线程安全有序 Span 记录、单行摘要裁剪与 `TraceMetrics` 指标统计）
- 变更：`backend/orchestrator/pipeline.py` 实现有界受控修复状态机（仅允许 `REPAIRABLE` 错误进入 `SQLRepairer`，硬上限 2 次，每次修复强制回流 `SQLValidator` 重检，安全违规与 `QUERY_TIMEOUT` 直接 `BLOCKED` 终止，超限返回 `MAX_REPAIR_EXCEEDED`，每请求默认独立 `TraceRecorder` 实现并发隔离）
- 新增：`backend/tests/core/{test_trace_recorder,test_repair_state_machine,test_reliability_regression}.py`（覆盖首次成功、1/2 轮修复、超限拒绝、修复产出恶意 SQL 拦截、安全/超时不修复、修复器异常、28 路并发隔离及真实 A+B+C 合流点 2 端到端回归）；`backend/tests/test_architecture.py` 新增 `observability/` 纯净性守护
- 验收：架构守护 7/7 通过；角色 A 核心/安全/合流回归 102 passed（2.35s）
