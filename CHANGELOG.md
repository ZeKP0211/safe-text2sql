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
