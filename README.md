# safe-text2sql

基于管道-过滤器架构的安全、可解释、可扩展 Text-to-SQL 智能查询系统，支持静态与运行时纵深校验、有界自动修复与全链路执行追踪（Trace）。

## 1. 目录结构与边界约定

```text
safe-text2sql/
├── backend/
│   ├── contracts/          # 公共数据模型、错误码与抽象接口（唯一声明位置，零外部驱动依赖）
│   ├── config/             # 运行配置加载与声明式 Schema 白名单策略（schema_policy.yaml）
│   ├── stubs/              # 离线测试桩（DB / LLM / Stage / 4 场景 Mock Orchestrator）
│   ├── bootstrap.py        # 依赖注入与运行装配入口（Mock / 真实管道切换点）
│   ├── api/                # FastAPI 路由入口（仅依赖 contracts / config / bootstrap）
│   ├── orchestrator/       # PipelineOrchestrator（集中编排、错误分类、有界修复与 Trace）
│   ├── stages/             # 六大独立阶段（禁止互相导入，禁止直接依赖具体 SDK/驱动）
│   ├── adapters/
│   │   ├── database/       # 数据库适配器实现（SQLite 等）
│   │   └── llm/            # LLM 提供商适配器实现（OpenAI 兼容等）
│   ├── observability/      # TraceRecorder 与可观测性实现
│   └── tests/              # 架构守护测试、基线/管道测试、安全测试、评测脚本
├── data/
│   ├── init_dev_fixture.py # 阶段 0 开发夹具建库脚本（3 张业务表 + 1 张隐藏敏感表）
│   ├── dev_fixture.db      # 阶段 0 共享 SQLite 开发夹具
│   └── benchmark_db/       # B01 正式业务库设计草稿与后续建库脚本
├── docs/
│   ├── api_mock.json       # POST /api/query 冻结 Schema 与 4 个确定性 Mock 样例
│   └── llm_io_spec.md      # B00 LLM 输入输出规范与桩响应契约
├── frontend/               # React + TypeScript + Vite + Ant Design 前端工程
├── .env.example            # 环境变量配置模板
└── pyproject.toml          # pytest 配置
```

## 2. 阶段 0 环境准备与启动指南

### 2.1 后端 Python 虚拟环境

建议使用 Python 3.11+ 创建独立虚拟环境（切勿将 `.venv` 或 `.env` 提交到 Git）：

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

### 2.2 环境变量与开发夹具

1. 复制环境变量模板（默认 `USE_MOCK_PIPELINE=true`，无需真实 LLM API Key 即可启动）：
   ```powershell
   Copy-Item .env.example .env
   ```
2. 如需重建确定性开发夹具数据库 `data/dev_fixture.db`：
   ```powershell
   python data/init_dev_fixture.py
   ```

### 2.3 启动后端 Mock API

```powershell
uvicorn backend.api.main:app --reload --port 8000
```

可用接口：
- `GET http://127.0.0.1:8000/health`：查看运行模式与当前适配器配置
- `GET http://127.0.0.1:8000/api/mock-scenarios`：查看阶段 0 冻结的 4 个 Mock 场景提示词
- `POST http://127.0.0.1:8000/api/query`：提交自然语言查询，返回统一 `QueryResponse`（含完整 Trace）

### 2.4 启动前端骨架（Node.js 18+）

```powershell
cd frontend
npm install
npm run dev
```

浏览器访问 `http://localhost:5173`，即可连接后端 Mock API 验证 4 个场景。前端类型检查命令：

```powershell
npm run typecheck
```

## 3. 测试与架构守护

每次提交或合并 PR 前，在仓库根目录运行：

```powershell
# 架构边界守护测试（AST 静态扫描，含相对导入检测）
python -m pytest backend/tests/test_architecture.py

# 运行当前全部后端测试
python -m pytest
```

## 4. 阶段 0 冻结基线索引

- **数据契约与抽象接口**：`backend/contracts/models.py`、`backend/contracts/errors.py`、`backend/contracts/interfaces.py`
- **API 契约与 4 场景 Mock**：`docs/api_mock.json`
- **LLM I/O 规范与错误预设（B00）**：`docs/llm_io_spec.md`
- **正式业务库 ER 草稿与白名单策略（B01）**：`data/benchmark_db/schema_draft.md`、`data/benchmark_db/schema_policy.draft.yaml`
- **开发夹具白名单策略**：`backend/config/schema_policy.yaml`
