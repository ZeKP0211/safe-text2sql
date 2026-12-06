# safe-text2sql

基于**模块化单体 + 管道-过滤器 + 适配器模式**的安全、可解释、可扩展 Text-to-SQL 智能查询系统，支持静态 AST 与数据库运行时纵深安全校验、启发式执行计划风险预警、ECharts 可视化推荐与全链路执行追踪（Trace）。

## 1. 核心架构与执行链路

```mermaid
flowchart LR
    U["React 前端 / FastAPI"] --> O["PipelineOrchestrator"]
    O --> S["SchemaProvider"]
    S --> G["SQLGenerator"]
    G --> V["SQLValidator (SQLGlot)"]
    V -->|通过| E["QueryExecutor + SQLiteAdapter"]
    E -->|成功| P["ResultPresenter (ECharts)"]
    P --> U
    V -->|安全拦截| B["BLOCKED 终止"]
    E -->|授权/超时拦截| B
    B --> U
```

- **纵深安全**：静态 SQLGlot AST 白名单校验（拦截写操作/DDL、多语句注入、隐藏表/敏感列/`SELECT *` 泄露、系统表探测、CTE/子查询/`UNION` 绕过、高危函数与递归 CTE）+ SQLite 只读模式（`mode=ro` + `PRAGMA query_only = ON`）+ 连接级 Authorizer + Progress Handler 超时/步数预算硬中断 + 行数上限截断。
- **依赖倒置与架构守护**：阶段间零互导、核心编排器与阶段层零具体驱动/SDK 依赖，由 `backend/tests/test_architecture.py` 通过 Python AST 自动守护。
- **当前里程碑**：已完成**合流点 1**（A 内核与安全 + B 业务库/AI 链路/评测集 + C 前端工作台/ResultPresenter/真实管道装配；受控多轮修复回路与独立 TraceRecorder 将在下一阶段接入）。

## 2. 目录结构与模块边界

```text
safe-text2sql/
├── backend/
│   ├── contracts/                 # 公共数据模型、错误码与抽象接口（唯一声明位置，零外部驱动依赖）
│   ├── config/                    # 运行配置加载与开发夹具白名单策略（schema_policy.yaml）
│   ├── stubs/                     # 离线测试桩（StubDB / StubLLM / StubStage / 4 场景 Mock Orchestrator）
│   ├── bootstrap.py               # 依赖注入与运行装配入口（USE_MOCK_PIPELINE 开关）
│   ├── api/                       # FastAPI 路由（仅依赖 contracts / config / bootstrap）
│   ├── orchestrator/              # PipelineOrchestrator 集中编排器
│   ├── stages/                    # 独立阶段（禁止互相导入）
│   │   ├── schema_provider.py     # 白名单 Schema 提取与双重过滤
│   │   ├── generator.py           # 方言感知 SQL 生成与代码围栏提取
│   │   ├── validator.py           # SQLGlot 静态安全与白名单校验
│   │   ├── executor.py            # 只读执行、EXPLAIN 风险预警与错误分类
│   │   ├── presenter.py           # 结果归一化、图表推荐（table/bar/line/pie）与 ECharts 配置
│   │   └── repairer.py            # SQL 修复阶段初版（仅处理可修复错误）
│   ├── adapters/
│   │   ├── database/sqlite_adapter.py  # 只读 SQLite + Authorizer + Progress Handler
│   │   └── llm/openai_adapter.py       # OpenAI 兼容 LLM 适配器（超时、有界网络重试、Token 统计）
│   └── tests/                     # 架构守护、核心、安全、AI、API、集成测试与评测集
│       ├── test_architecture.py
│       ├── test_presenter_and_ext.py
│       ├── core/ | security/ | ai/ | api/ | pipeline/ | integration/
│       └── eval/{benchmark.json, security_cases.json}
├── data/
│   ├── init_dev_fixture.py        # 3 表开发夹具建库脚本 + dev_fixture.db
│   └── benchmark_db/              # 6 表正式电商业务库（init_benchmark_db.py / ecommerce.db / schema_policy.yaml）
├── docs/
│   ├── api_mock.json              # POST /api/query 冻结 Schema 与 4 场景 Mock 样例
│   ├── llm_io_spec.md             # LLM 输入输出规范与桩响应契约
│   └── demo/                      # C24 契约核对表、API 冒烟脚本（c24-api-smoke.ps1）等
├── frontend/                      # React 18 + TypeScript + Vite + Ant Design 5 + ECharts 查询工作台
├── .env.example                   # 环境变量模板（切勿提交 .env）
├── PROGRESS.md                    # 覆盖式团队进度看板
├── CHANGELOG.md                   # 追加式功能变更记录
└── pyproject.toml                 # pytest 配置
```

## 3. 环境准备与数据库初始化

### 3.1 后端 Python 环境（Python 3.11+）

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

### 3.2 环境变量配置

复制模板为本地 `.env`（已被 `.gitignore` 忽略，切勿提交含 API Key 的 `.env`）：

```powershell
Copy-Item .env.example .env
```

关键变量说明：
- `USE_MOCK_PIPELINE`：`true` 走 4 场景确定性 Mock；`false` 走真实 A+B+C 管道
- `DB_PROVIDER`：`sqlite`（或 `stub`）
- `DB_PATH` / `SCHEMA_POLICY_PATH`：
  - 开发夹具（默认）：`data/dev_fixture.db` + `backend/config/schema_policy.yaml`
  - 正式电商业务库：`data/benchmark_db/ecommerce.db` + `data/benchmark_db/schema_policy.yaml`
- `LLM_PROVIDER`：`openai`（兼容 OpenAI 协议端点）或 `stub`（离线测试）
- `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `LLM_MODEL`：模型认证与端点配置

### 3.3 重建数据库（可选，仓库已附带确定性 SQLite 文件）

```powershell
# 重建 3 表开发夹具
python data/init_dev_fixture.py

# 重建 6 表正式电商业务库
python data/benchmark_db/init_benchmark_db.py
```

## 4. 项目启动命令

需要开两个终端分别启动后端（`8000`）和前端（`5173`）。

> **注意**：后端仅读取进程环境变量，不会自动加载 `.env`。如需读取 `.env`，启动 `uvicorn` 时请显式加上 `--env-file .env`。

### 4.1 启动后端（仓库根目录）

**方式 A：真实管道 + 真实 LLM（读取 `.env` 配置）**
确保 `.env` 中已设置 `USE_MOCK_PIPELINE=false` 与 `OPENAI_API_KEY`：
```powershell
python -m uvicorn backend.api.main:app --reload --port 8000 --env-file .env
```

**方式 B：真实管道 + 离线 Stub LLM（无需 API Key，验证真实 SQLite/校验/执行/图表全链路）**
```powershell
# Windows PowerShell
$env:USE_MOCK_PIPELINE="false"; $env:DB_PROVIDER="sqlite"; $env:LLM_PROVIDER="stub"; python -m uvicorn backend.api.main:app --reload --port 8000

# macOS / Linux
USE_MOCK_PIPELINE=false DB_PROVIDER=sqlite LLM_PROVIDER=stub python -m uvicorn backend.api.main:app --reload --port 8000
```

**方式 C：纯 Mock 模式（4 个确定性演示场景，默认模式）**
```powershell
# Windows PowerShell
$env:USE_MOCK_PIPELINE="true"; python -m uvicorn backend.api.main:app --reload --port 8000

# macOS / Linux
USE_MOCK_PIPELINE=true python -m uvicorn backend.api.main:app --reload --port 8000
```

验证后端健康状态：
```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

主要接口：
- `GET http://127.0.0.1:8000/health`：查看当前运行模式与适配器配置
- `GET http://127.0.0.1:8000/api/mock-scenarios`：获取 4 个 Mock 演示场景提示词
- `POST http://127.0.0.1:8000/api/query`：执行自然语言查询并返回统一 `QueryResponse`

### 4.2 启动前端（Node.js 18+）

开发态保持 `frontend/.env*` 中 `VITE_API_BASE_URL` 为空，由 Vite 自动将 `/api` 与 `/health` 代理至 `http://127.0.0.1:8000`：

```powershell
cd frontend
npm install
npm run dev
```

启动后在浏览器访问：`http://localhost:5173`

## 5. 测试与验收命令

### 5.1 后端全量测试与架构守护（仓库根目录）

```powershell
# 运行全量后端测试（架构守护、核心、安全、AI、API、三轨集成）
python -m pytest -q

# 单独运行架构边界守护测试
python -m pytest backend/tests/test_architecture.py -q

# 按模块运行
python -m pytest backend/tests/security/ -q
python -m pytest backend/tests/integration/ -q
```

### 5.2 真实管道 HTTP 契约冒烟脚本

先以 `USE_MOCK_PIPELINE=false` 启动后端，再执行：

```powershell
powershell -ExecutionPolicy Bypass -File docs/demo/c24-api-smoke.ps1
```

（如需先验证 Mock 模式，可附加 `-UseMock` 参数。）

### 5.3 前端类型检查与生产构建

```powershell
cd frontend
npm run typecheck
npm run build
```

## 6. 核心文档索引

- **进度与变更**：`PROGRESS.md`、`CHANGELOG.md`
- **数据契约与错误码**：`backend/contracts/models.py`、`backend/contracts/errors.py`、`backend/contracts/interfaces.py`
- **API 契约与 4 场景 Mock**：`docs/api_mock.json`
- **前后端契约核对表**：`docs/demo/contract-mapping.md`
- **LLM I/O 规范与桩预设**：`docs/llm_io_spec.md`
- **正式电商业务库设计**：`data/benchmark_db/schema_draft.md`、`data/benchmark_db/schema_policy.yaml`
