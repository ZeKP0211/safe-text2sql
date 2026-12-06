# C 轨合流准备材料

本目录归 C 轨道（前端），存放 C24 第一次合流用得上的材料。三份文件都不修改 `backend/` 代码，只做核对与调用。

| 文件 | 用途 |
|---|---|
| [contract-mapping.md](contract-mapping.md) | 响应契约逐字段核对表：字段 → UI 展示点 → 可空性 → 合流风险，合流当天按表验收 |
| [c24-api-smoke.ps1](c24-api-smoke.ps1) | C24 API 冒烟脚本：按契约断言 4 类请求（普通 / JOIN / 聚合 / 安全拦截），支持 Mock 自检与真实管道核对 |
| [c20-presenter-spec.md](c20-presenter-spec.md) | C20 `ResultPresenter` 设计清单与实现记录（已实施：`backend/stages/presenter.py`） |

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

脚本保存为 UTF-8 with BOM，兼容 Windows PowerShell 5.1；若提示「未数字签名」，按上面的 `-ExecutionPolicy Bypass` 运行，或先 `Unblock-File docs/demo/c24-api-smoke.ps1`。

退出码：`0` 全部通过；`1` 存在契约违约；`2` 后端仍处于 Mock 或真实管道未接入（501）；`3` 后端不可达。
