# C 轨合流准备材料

本目录归 C 轨道（前端），存放 C24 第一次合流用得上的材料。三份文件都不修改 `backend/` 代码，只做核对与调用。

| 文件 | 用途 |
|---|---|
| [contract-mapping.md](contract-mapping.md) | 响应契约逐字段核对表：字段 → UI 展示点 → 可空性 → 合流风险，合流当天按表验收 |
| [c24-api-smoke.ps1](c24-api-smoke.ps1) | C24 API 冒烟脚本：按契约断言 4 类请求（普通 / JOIN / 聚合 / 安全拦截），支持 Mock 自检与真实管道核对 |
| [c33-repair-smoke.ps1](c33-repair-smoke.ps1) | C33 有界修复冒烟脚本：8 个场景、65 项断言（首次成功 / 一轮修复×2 / 安全拦截 / 越权表 / 两次修复失败 `MAX_REPAIR_EXCEEDED` / 运行时超时 `QUERY_TIMEOUT` / 修复产出越权 SQL 被重检拦截） |
| [c30-history-api.md](c30-history-api.md) | C30 历史持久化接口说明：三端点、快照回看、保留策略、配置项与已知限制（无鉴权、单进程） |
| [c30-history-smoke.ps1](c30-history-smoke.ps1) | C30 历史冒烟脚本：查询自动入档 → 列表 → 详情快照 → 未知 id 404 → 清空，18 项断言 |
| [c20-presenter-spec.md](c20-presenter-spec.md) | C20 `ResultPresenter` 设计清单与实现记录（已实施：`backend/stages/presenter.py`） |
| [llm_check.py](llm_check.py) | LLM 连通性自检：打印「实际生效」的 provider/model/endpoint/key 指纹，真实发一次最小请求，并把 401/403/402/429/代理错误翻译成可执行结论 |
| [extension-evidence.md](extension-evidence.md) | C31/C32 扩展实证页：配置级替换（换端点+模型，核心 0 行改动）的统计、实测记录与复现步骤，供 C40 与答辩引用 |

## 使用顺序

1. 合流前：读一遍 [contract-mapping.md](contract-mapping.md)，确认前端对每个字段的假设。
2. A/B 就绪后：

   ```powershell
   python -m uvicorn backend.api.main:app --port 8000
   powershell -ExecutionPolicy Bypass -File docs/demo/c24-api-smoke.ps1   # 真实管道
   ```

3. Mock 自检（验证脚本本身，不需要 A/B）：

   ```powershell
   powershell -ExecutionPolicy Bypass -File docs/demo/c24-api-smoke.ps1 -UseMock
   ```

   已安装 PowerShell 7 时也可用 `pwsh -File ...`。

5. 真实模型报 `LLM_ERROR` 时，先跑自检，别猜：

   ```powershell
   python docs/demo/llm_check.py --env-file .env
   ```

   它会打印**实际生效**的 provider / model / endpoint / key 指纹（并标出哪些值来自进程环境、压过了 `.env`），
   再真实发一次最小请求。常见结论：

   | 现象 | 含义 |
   |---|---|
   | `401` | Key 无效，或 Key 与端点不是同一家 |
   | `403` | 端点与 Key 不匹配、模型无权限、网关/风控拦截 |
   | `402` | 余额不足 |
   | `InvalidURL` | `NO_PROXY` 里有 `[::1]`，httpx 解析崩溃（请求根本没发出去） |

   > `uvicorn --env-file` 用的是 `load_dotenv(override=False)`：**shell 里已存在的 `OPENAI_BASE_URL` / `OPENAI_API_KEY` 会静默压过 `.env`**。这是 403 最常见的来源，`/health` 现在会回显 `llm_model`、`llm_endpoint`、`llm_key_configured` 便于比对。

4. 第二次合流（C33，有界修复回路）需在真实管道 + 确定性 StubLLM 下验证：

   ```powershell
   $env:USE_MOCK_PIPELINE="false"; $env:LLM_PROVIDER="stub"
   python -m uvicorn backend.api.main:app --port 8000
   powershell -ExecutionPolicy Bypass -File docs/demo/c33-repair-smoke.ps1
   ```

   `LLM_PROVIDER=stub` 时，StubLLMAdapter 会把带「语法错误」的问题路由到坏 SQL、把修复 Prompt 路由到合法 SQL，因此一轮修复路径可离线复现；换成真实模型后脚本断言不变。

   > 场景 6/7/8 依赖 StubLLM 的确定性路由（问题里带「两次修复失败」/「超时探针」/「越权注入」），
   > 且场景 7 需要后端使用默认 `QUERY_TIMEOUT_SECONDS=5.0`（单次约等 5 秒）。只想跑快速回归时加 `-SkipTimeout`。

脚本保存为 UTF-8 with BOM，兼容 Windows PowerShell 5.1；若提示「未数字签名」，按上面的 `-ExecutionPolicy Bypass` 运行，或先 `Unblock-File docs/demo/c24-api-smoke.ps1`。

退出码：`0` 全部通过；`1` 存在契约违约；`2` 后端仍处于 Mock 或真实管道未接入（501）；`3` 后端不可达。
