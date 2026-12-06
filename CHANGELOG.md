# CHANGELOG

> 追加式维护：每个功能一条，接在末尾，只增不删、不改旧条目。
> 格式：`## 日期 · 任务ID 标题` + 新增 / 变更 / 验收

## 2026-12-06 · 阶段 0 + C10–C12 基线

- 新增：`backend/contracts/` 冻结契约、`backend/stubs/` 四场景桩、`data/dev_fixture.db`、`docs/api_mock.json`
- 新增：FastAPI `/api/query`、`/health`、`/api/mock-scenarios`；`backend/bootstrap.py` 集中装配 Mock / 真实切换
- 新增：前端 Vite + React 18 + TS + antd 骨架、`src/types/api.ts`、`src/api/client.ts`
- 验收：`python -m pytest -q` 14 passed；`tsc --noEmit` 通过；4 个 Mock 场景接口可用
