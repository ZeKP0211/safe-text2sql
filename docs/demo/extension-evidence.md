# C31 / C32 扩展实证页：配置级替换（不做独立适配器）

> 归属：C 轨道（`docs/demo/`）。性质：**证据页**，不改任何 `backend/` 代码。
> 用途：C40「执行提供商切换实验、统计新增文件与核心差异」的原始记录，答辩「可修改性」一页的数据源。
> 记录时间：2026-12-06 · 环境：`main` + `fix/llm-error-diagnostics`，真实 DeepSeek 端点。

## 1. 结论（口径）

| 任务 | 结论 | 说明 |
|---|---|---|
| C31 第二适配器 | **结项：不做独立实现** | 按《Text-to-SQL_三人详细分工计划》§6 的允许口径，以**配置级替换**作为扩展实证 |
| C32 扩展配置 | **不做** | 不在装配层注册独立 provider 名；`create_llm_adapter` 保持 `openai` / `stub` 两个分支 |

一句话：**换提供商 = 改两个环境变量，仓库代码 0 行改动。** 这不是「第二个适配器」，不要对外这样表述。

## 2. 判定依据（为什么这是合法收口）

| 出处 | 原文 | 本页对应 |
|---|---|---|
| 计划 §6 第二适配器 | 「如果两家供应商完全兼容、只需改变 base_url/model，则**如实记录为配置级替换实证**；若需要独立适配器，应体现真实协议、响应结构、认证等差异，**避免仅为展示而重复包装相同实现**」 | 采用前半句；不做重复包装 |
| 计划 §8.1 交付关系 | 「C → B：第二适配器扩展变更统计」 | 本页第 3 节即该统计 |
| AGENTS.md §2 | `backend/adapters/llm/`（**第二** LLM 适配器）归 C；`openai_adapter.py`（第一个）归 B | 未动 B 的文件 |

## 3. 实证表（C40 直接取用）

### 3.1 切换前后对比

| 维度 | 切换前（默认模板） | 切换后（本次实测） |
|---|---|---|
| `LLM_PROVIDER` | `openai` | `openai`（不变） |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | `https://api.deepseek.com` |
| `LLM_MODEL` | `gpt-4o-mini` | `deepseek-flash` |
| 使用的适配器类 | `OpenAILLMAdapter` | `OpenAILLMAdapter`（同一份代码，388 行） |
| 五阶段管道 | 不变 | 不变 |

### 3.2 改动统计（核心 0 行）

| 统计项 | 数量 |
|---|---|
| 新增文件（`backend/`） | **0** |
| 修改的仓库文件 | **0**（切换只写 `.env`，该文件不入库） |
| `backend/orchestrator/` 改动 | **0 行** |
| `backend/stages/` 改动 | **0 行** |
| `backend/adapters/` 改动 | **0 行** |
| `backend/api/` 改动 | **0 行** |

`git status --short` 在切换后为空，是本表的机器可验证形式。

### 3.3 若改走「独立适配器」路线的改动面（评估，未采用）

| 项 | 估算 |
|---|---|
| 新增文件 | 1 个（`backend/adapters/llm/<provider>_adapter.py`，量级参考 `openai_adapter.py` 的 388 行） |
| `backend/bootstrap.py` 改动 | `create_llm_adapter` 加 1 个分支，约 6～10 行 |
| `backend/orchestrator/`、`backend/stages/` 改动 | 仍为 **0 行**（架构守护禁止阶段层 import 具体 SDK） |

结论：两条路线的差别只在「适配器层」，**核心管道在两种情况下都是 0 行**——这正是可修改性的论点。

## 4. 实测记录（真实调用，非 Mock）

### 4.1 生效配置

```json
{
  "status": "ok",
  "use_mock_pipeline": false,
  "db_provider": "sqlite",
  "llm_provider": "openai",
  "llm_model": "deepseek-flash",
  "llm_endpoint": "api.deepseek.com",
  "llm_key_configured": true
}
```

> `llm_endpoint` 与 `llm_key_configured` 两个字段由 `fix/llm-error-diagnostics` 分支引入；未合入该分支时 `/health` 只返回前 4 项，其余不变。

### 4.2 一次真实端到端查询

| 项 | 结果 |
|---|---|
| 问题 | 列出研发部所有员工的姓名、职位和入职日期 |
| `status` | `success` |
| 返回行数 | 3 |
| `repair_count` | 0 |
| 阶段轨迹 | `schema_provider → sql_generator → sql_validator → query_executor → result_presenter`，全部 `success` |

同一套代码在切换端点前（OpenAI 兼容默认值）与切换后（DeepSeek）走的是完全相同的五阶段路径，无分支逻辑差异。

## 5. 复现步骤（Windows PowerShell）

```powershell
# 1. 确认 .env 里的三项（其余保持模板默认）
#    LLM_PROVIDER=openai
#    OPENAI_BASE_URL=https://api.deepseek.com
#    LLM_MODEL=deepseek-flash

# 2. 启动真实管道
python -m uvicorn backend.api.main:app --port 8000 --env-file .env

# 3. 核对「实际生效」的端点与模型
Invoke-RestMethod http://127.0.0.1:8000/health
#    期望：llm_endpoint = api.deepseek.com、llm_model = deepseek-flash、llm_key_configured = true

# 4. 发一次真实查询
$body = @{ question = "列出研发部所有员工的姓名、职位和入职日期" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/query -ContentType "application/json" -Body $body
#    期望：status = success，rows 非空

# 5. 复现「核心 0 行」
git status --short     # 期望：空
```

踩坑提醒（都已在 `llm_check.py` 与 `.env.example` 中标注）：

- `uvicorn --env-file` 用 `load_dotenv(override=False)`：**shell 里已有的 `OPENAI_BASE_URL` / `OPENAI_API_KEY` 会静默压过 `.env`**，此时再跑会得到 401/403，而不是「配置没生效」。先用 `/health` 或 `python docs/demo/llm_check.py --env-file .env` 确认端点。
- `NO_PROXY` 里带 `[::1]` 会让 `httpx` 抛 `InvalidURL`，请求根本没发出去。去掉该片段。

## 6. 已知取舍与风险

| 风险 | 影响 | 处理 |
|---|---|---|
| 不是第二个适配器实例 | 若评审要求「独立实现 + 契约测试」，本方案不满足该项字面要求 | 本页第 2、3.3 节给出依据与改动面评估；答辩时如实表述为「配置级替换」 |
| C32 未做 | `LLM_PROVIDER=deepseek` 这类语义化名字不可用，必须保持 `openai`，配置可读性差、易误解 | 已在 `.env.example` 加注释说明；如改主意，改动点集中在 `create_llm_adapter` 一个函数 |
| 只证明「同协议」可替换 | 无法证明「协议不兼容（如 Anthropic）」时的可替换性 | 由架构守护测试（阶段层不得 import 具体 SDK）+ 3.3 节改动面评估间接支撑 |

## 7. 与 C40 的对接

C40 的表建议按下面列头填写，本页即为其中第一、二行的数据来源：

| 切换对象 | 新增文件 | 核心改动行数 | 验证方式 | 结论 |
|---|---|---|---|---|
| LLM 提供商（OpenAI → DeepSeek） | 0 | 0 | `/health` 回显 + 一次真实查询 | 配置级替换可行 |
| 数据库（SQLite → 其他） | 待 C40 补 | 待 C40 补 | `create_database_adapter` 分支 | 未做 |
