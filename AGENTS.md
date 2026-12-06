# AGENTS.md

面向在本仓库中工作的 AI 编码代理，只讲「怎么干活」。

**需求真相源**（冲突时以它们为准，并在回复里回报）：

- `Text-to-SQL_三人详细分工计划.md`：任务 ID、验收标准、合流点
- `Text-to-SQL_智能查询系统_软件架构设计方案.md`：模块边界、质量属性

本文件默认服务 **C 轨道「前端部分」代理**；A/B 的目录边界与红线同样适用。

## 1. 项目与固定链路

安全 Text-to-SQL 查询系统（3 人 / 4 周）。六阶段由 `PipelineOrchestrator` 集中调度：

`SchemaProvider → SQLGenerator → SQLValidator → QueryExecutor → ResultPresenter`；
可修复错误经 `SQLRepairer` 回流 `SQLValidator`（最多 2 次）。

技术栈：Python 3.11 + FastAPI + Pydantic v2 + SQLGlot；React 18 + TypeScript + Ant Design 5 + ECharts（Vite）。

## 2. 目录所有权

| 轨道 | 路径 |
|---|---|
| A 内核与安全 | `backend/orchestrator/`、`backend/stages/{validator,executor}.py`、`backend/adapters/database/sqlite_adapter.py`、`backend/observability/`、`backend/tests/{security,core}/`、`backend/tests/test_architecture.py`、`docs/adr/ADR-01~03`、`docs/architecture/` |
| B AI 与评测 | `backend/stages/{schema_provider,generator,repairer}.py`、`backend/adapters/llm/openai_adapter.py`、`data/benchmark_db/`、`backend/tests/{ai,eval}/`、`docs/adr/ADR-04`、`docs/evaluation/` |
| **C 前端（本代理）** | `frontend/`、`docs/demo/` |
| C 后端扩展 | `backend/api/`、`backend/bootstrap.py`、`backend/stages/presenter.py`、`backend/adapters/llm/`（第二 LLM 适配器）、`backend/adapters/database/`（第二数据库适配器）、`backend/tests/api/`、`backend/tests/test_presenter_and_ext.py`、`.env.example` |
| 公共基线 | `backend/contracts/`（A）、`backend/stubs/`（A 维护，B/C 提 PR 贡献）、`backend/config/`、`data/dev_fixture.db`、`docs/api_mock.json`（C 维护、三人共用） |

- 适配器按仓库分包 `backend/adapters/database/`、`backend/adapters/llm/` 为准（《分工计划》§2 写的是 `adapters/*_adapter.py`）。
- `backend/contracts/` 不要私自改：单独提 PR 并经 A、B 确认，同时说明受影响的模块。
- `README.md` 归 C：前端提供前端章节内容，由 C 后端合并。

## 3. C 轨道拆解：前端到哪为止

C 同时管表现层与接入层/扩展，**本代理只做表现层**（`frontend/`、`docs/demo/`）。

- **你的**：C12 骨架、C13 查询工作台、C21 ECharts 组件、C22 SQL 高亮/风险标签/拒绝原因、C23 Trace 时间线、C30 异常态/示例问题/历史；C24、C33 只做前端侧的字段映射与展示验证。
- **不是你的**：C10/C11（路由与 bootstrap）、C20（presenter）、C31/C32（第二适配器与装配配置）、C40（扩展实证统计）。
- 需要后端配合（新接口、错误映射、CORS、新 Mock 场景）→ 写清需求交给 C 后端或 A，**不要自己动 `backend/`**。
- 前端不做安全判定：不自己过滤 SQL、不重算白名单。

## 4. 环境与命令

```powershell
# 仓库根目录：Mock API（默认 USE_MOCK_PIPELINE=true，无需 API Key）
python -m uvicorn backend.api.main:app --reload --port 8000
Invoke-RestMethod http://127.0.0.1:8000/health

# 后端测试
python -m pytest -q
python -m pytest backend/tests/test_architecture.py -q

# frontend/
npm install
npm run dev          # 5173；/api 与 /health 代理到 8000
npm run typecheck
npm run build        # 交付前必须通过
```

已知事实：无 `pnpm`，用 `npm`；`data/dev_fixture.db` 已生成；`docs/api_mock.json` 是冻结样例；终端 GBK，看中文用文件读取工具。

`.env` 不会自动加载：后端只读 `os.getenv`（需要时用 `uvicorn --env-file .env`），vite 只读 `frontend/.env*`。开发态保持 `VITE_API_BASE_URL` 为空，走代理。

## 5. 数据契约要点

**判业务结果只看 `status`**（`success | blocked | failed`），不看 HTTP 码——安全拦截也是 200；只有 fetch 抛错或非 2xx 才是请求失败。

- `data` 可能为 `null`（blocked）；列序与列名取 `data.columns`，不要用 `Object.keys(rows[0])`。
- `null` / 缺值渲染为灰色 `NULL`；`truncated=true` 必须提示「结果已截断」。
- `error.category` 决定样式：`security_violation` 红、`repairable` 黄、`execution_limit` 橙（不可修复）、`system_error` 橙。**错误码只消费，不得新增或改名。**
- `repair_history[].attempt` 从 1 开始；`trace[].attempt` 首次为 0；`trace` 按 `step_index` 排序。
- 修复路径中每个 `sql_repairer` 后必紧跟 `sql_validator`。

## 6. Mock 优先

前端功能先在 `USE_MOCK_PIPELINE=true` 下用 4 个确定性场景做完，再接真实管道（C24/C33）。

`mock_scenario`：`normal_query` / `chart_query` / `security_blocked` / `repaired_success`。请求与完整响应样例见 `docs/api_mock.json`；只在 Mock 模式生效。需要新场景 → 提 PR 改 `backend/stubs/`，由 A 确认。

## 7. 前端编码约定

- TS `strict`；不用 `any`，`echarts_option` 用 `Record<string, unknown>`。
- HTTP 只在 `src/api/client.ts`；组件不 `fetch`、不读 `import.meta.env`。
- `src/types/api.ts` 只增不改；视图态类型放 `src/types/ui.ts`。
- `pages/` 组合、`components/` 纯展示、`hooks/` 管请求与状态；不引状态库。
- **禁止 `dangerouslySetInnerHTML`**：SQL、`message`、`summary` 一律按文本渲染。
- 用 antd 组件与主题 token，不散落色值；文案与注释用中文；新增运行时依赖先说明理由。

## 8. 禁止事项

- 改 `backend/`（含 `contracts/`、`stubs/`、`config/`）或放宽 `test_architecture.py` 规则；越界 import 会被架构守护测试拦。
- 前端硬编码 Mock 响应、伪造 `QueryResponse`、做安全判定、按 HTTP 码判业务结果。
- 提交 `.env`、`node_modules/`、`frontend/dist/`、真实个人数据。

## 9. 进度与变更记录

每完成一个功能（PR 合入前）必须同步，两个文件都是共用文件，只动自己那段：

- `PROGRESS.md`：**覆盖式**重写（不追加、不留历史），≤ 40 行，只写「现状 / 下一步」；按 A / B / C 前端 / C 后端分段，只改自己那节。
- `CHANGELOG.md`：**追加式**（只增不删），每个功能一条接在末尾；格式 `## 日期 · 任务ID 标题` + 新增 / 变更 / 验收。

## 10. 完成定义（DoD）

- [ ] 已更新 `PROGRESS.md`（覆盖式）与 `CHANGELOG.md`（追加式）
- [ ] `npm run typecheck`、`npm run build` 通过
- [ ] `python -m pytest backend/tests/test_architecture.py -q` 通过
- [ ] 4 个 Mock 场景手测通过，未破坏已有场景
- [ ] 空结果 / 网络失败 / 截断有对应 UI，无白屏、无无限 loading
- [ ] `git diff --name-only` 只落在 `frontend/`（或 `docs/demo/`）
- [ ] 分支 `feat/c-<任务ID>-<简述>`；PR 至少 1 人 review

## 11. 卡住时

- 契约字段缺失或语义不清 → 找 A，不要在前端猜字段。
- 需要新 Mock 场景或改桩 → 提 PR 改 `backend/stubs/`，由 A 确认。
- 真实生成/修复链路不通 → 找 B，期间继续用 Mock。
- 安全判定、重试次数、错误码归属 → 找 A，不要加「补救式」过滤。
