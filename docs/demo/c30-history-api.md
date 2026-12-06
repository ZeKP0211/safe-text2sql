# C30 查询历史持久化接口说明

历史从「会话级内存列表」升级为「服务端 SQLite 快照」，刷新页面、重开浏览器后仍可回看当次查询的表格、图表、SQL 与 Trace。

## 1. 端点

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/history?limit=20&offset=0` | 历史列表（摘要，**不含响应体**） |
| `GET` | `/api/history/{id}` | 完整快照，前端据此回看而不重新执行 |
| `DELETE` | `/api/history` | 清空历史（演示用），返回 `204` |

`limit` 取值 `1..100`，`offset >= 0`，越界返回 `422`。

### 列表响应

```json
{
  "enabled": true,
  "items": [
    {
      "id": "3f9c1a7e5b2d4c8e9f0a1b2c3d4e5f60",
      "trace_id": "tr_mock_normal_001",
      "created_at": "2026-12-06T08:21:33.512340+00:00",
      "question": "列出研发部所有员工的姓名、职位和入职日期",
      "status": "success",
      "duration_ms": 41.2,
      "repair_count": 0,
      "row_count": 3,
      "error_code": null
    }
  ],
  "has_more": false
}
```

`enabled=false` 表示服务端关闭了持久化（或注入了空存储），此时前端降级为会话内存列表，而不是报错。

### 详情响应

```json
{
  "item": { "...": "同上" },
  "request": { "question": "...", "dialect": "sqlite", "max_rows": 100, "mock_scenario": null },
  "response": { "...": "完整的 QueryResponse，与当次 POST /api/query 返回一致" }
}
```

未知 id → `404 {"detail": "history record not found"}`。

## 2. 存储

| 项 | 值 |
|---|---|
| 文件 | `data/runtime/history.db`（`data/runtime/` 已 gitignore） |
| 表 | `query_history`，主键 `id`（`uuid4().hex`） |
| 索引 | `(created_at DESC, id DESC)` |
| 连接 | 每次操作新建连接，`WAL` + `busy_timeout=5000` |
| 版本 | `PRAGMA user_version = 1` |

**主键不是 `trace_id`**：Mock 管道的 `trace_id` 是写死常量（`tr_mock_normal_001` 等），同一场景重复执行会撞主键。

保留策略：每次写入后按 `HISTORY_MAX_RECORDS`（默认 200）裁剪，只留最新的若干条。

## 3. 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `HISTORY_ENABLED` | `true`（环境未设置时） | 置 `false` 完全关闭持久化，查询不受影响 |
| `HISTORY_DB_PATH` | `data/runtime/history.db` | 库文件位置 |
| `HISTORY_MAX_RECORDS` | `200` | 保留条数上限 |

注意默认值的两段式设计：**`get_settings()`（`uvicorn` 启动）默认为开**，而**显式 `AppSettings(...)`（pytest、嵌入式）默认为关**，保证测试不会在仓库里留下库文件。`/health` 会回显 `history_enabled` 便于核对。

## 4. 前端行为

| 场景 | 行为 |
|---|---|
| 服务端可用 | 卡片头显示「已持久化」，列表来自 `GET /api/history` |
| 后端不可达 / 老版本无此接口 | 自动降级为会话内存列表，卡片头显示「仅本次会话」，「查看结果」置灰 |
| 点「查看结果」 | 取详情快照渲染，结果区顶部提示「正在查看历史快照 · 时间 · 非实时结果」 |
| 点「重新执行」 | 服务端记录用原 `request` 重跑；内存记录按问题与场景重跑 |
| 提交新查询 | 自动退出回看态，展示实时结果 |
| 关闭持久化（`enabled=false`） | 与「后端不可达」同路径，用内存列表 |

## 5. 已知限制

- **无鉴权**：任何能访问后端端口的人都可以读列表、看详情、清空历史。课程单机部署范围接受，生产环境需前置认证。
- **单进程假设**：多 worker 时各自持有连接，靠 WAL + `busy_timeout` 保证不报错，但无跨进程协调。
- **体积**：单条约 40 KB（100 行 × 10 列 + trace）；`MAX_ROWS=1000` 时单条最坏约 400 KB，靠 200 条上限兜底，未做 payload 截断。
- **写库失败不影响查询**：`/api/query` 捕获异常只记 warning，结果照常返回——可观测性不能变成可用性单点。

## 6. 复现

```powershell
# 默认即开启（未设置 HISTORY_ENABLED）
python -m uvicorn backend.api.main:app --port 8000

# 冒烟：查询 → 列表 → 详情 → 清空
powershell -ExecutionPolicy Bypass -File docs/demo/c30-history-smoke.ps1
```

手工核对：

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/query `
  -ContentType 'application/json; charset=utf-8' `
  -Body '{"question":"列出研发部所有员工的姓名、职位和入职日期","mock_scenario":"normal_query"}'
(Invoke-RestMethod http://127.0.0.1:8000/api/history).items
```

跑完可以删掉 `data/runtime/`，不影响任何已提交内容。
