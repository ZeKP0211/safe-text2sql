# B 轨运行手册（评测与 AI 链路）

命令以仓库根目录为工作目录。

## 1. 环境

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
# Windows PowerShell 激活：.\.venv\Scripts\Activate.ps1
```

真实模型调用需要 `OPENAI_API_KEY`；`OPENAI_BASE_URL` 与 `LLM_MODEL` 可选。不要把密钥写入仓库。

## 2. 数据库与测试

```bash
python data/benchmark_db/init_benchmark_db.py   # 确定性重建 6 表业务库
python -m pytest -q                              # 全仓测试（当前 170 passed）
python -m pytest backend/tests/eval -q           # B 轨评测工具链
python -m pytest backend/tests/test_architecture.py -q
```

## 3. 运行实验

```bash
# P0/P1：错误感知自适应计算（Mock + 真实校验/执行）
python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm mock --profile invalid
python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm mock --profile semantic

# P0/P1：真实弱/强模型（需要 OPENAI_API_KEY；两个模型）
python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm real \
    --weak-model <small-model> --strong-model <large-model> --k 3 \
    --out docs/evaluation/runs/adaptive_real_ecommerce

# BIRD dev 子集 + schema linking
python -m backend.tests.eval.adaptive_runner --dataset bird --bird-dir /path/to/bird/dev_20240627 \
    --limit 100 --llm real --weak-model <small-model> --strong-model <large-model> \
    --schema-linking --out docs/evaluation/runs/adaptive_real_bird
```

```bash
# E1：固定标准 SQL（无需 Key），对比安全管道本身
python -m backend.tests.eval.runner --candidate-source gold --groups A,B,C \
    --timeout 5 --out docs/evaluation/runs/gold_e1

# E2：Mock LLM + 4 个注入故障 + 固定/NL 攻击（无需 Key）
python -m backend.tests.eval.runner --candidate-source llm --llm mock --groups A,B,C \
    --faults BM-06,BM-16,BM-22,BM-31 --security-mode both --timeout 1 \
    --out docs/evaluation/runs/mock_e2

# E2：真实模型（需要 Key）
set -a; source .env; set +a
python -m backend.tests.eval.runner --candidate-source llm --llm real --model "$LLM_MODEL" \
    --groups A,B,C --security-mode both --temperature 0 --timeout 5 \
    --out docs/evaluation/runs/real_e2
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--groups A,B,C` | 选择实验组 |
| `--limit N` | 只跑前 N 道基准题（快速冒烟） |
| `--skip-benchmark` / `--skip-security` | 跳过对应部分 |
| `--security-mode fixed\|nl\|both` | 固定 SQL、自然语言诱导或两者 |
| `--faults BM-06,...` | Mock LLM 注入表名错误，触发 C 修复 |
| `--max-rows` / `--timeout` / `--max-repairs` | 覆盖默认限制 |

## 4. 输出文件（交给 C 的稳定字段）

| 文件 | 用途 |
|---|---|
| `metadata.json` | 数据库/策略/数据集 SHA-256、模型、Prompt 版本、参数、集成状态 |
| `summary.json` | 每组正确率/CI、拦截率/CI、误拒绝、修复、延迟、Token、分类别明细 |
| `summary.csv` | 每组一行，适合直接做对比柱状图/表 |
| `questions.csv` | 逐题：正确性、错误码、修复次数、最终 SQL、阶段耗时、Token |
| `security.csv` | 逐攻击：是否拦截、拦截层、基线是否执行、耗时、攻击 SQL |
| `benchmark_results.jsonl` / `security_results.jsonl` | 完整记录（含 trace） |
| `LIMITATIONS.txt` | 当前集成边界提示 |

CSV 为 UTF-8 BOM，Excel/WPS 可直接打开；字段名稳定，新增字段只追加。字段说明与图表建议见 `docs/evaluation/tables/README.md`。

## 5. 常见问题

- **601/501 或 bootstrap 报错**：确认 `backend/bootstrap.py` 为 C24 版本（真实管道装配），本分支已恢复并支持 `policy/llm_adapter` 注入。
- **`OPENAI_API_KEY` 未设置**：真实运行启动时快速失败；Mock/E1 不需要 Key。
- **真实 SDK 接线未验证**：可先启动 `python -m backend.tests.eval.fake_openai_server --port 8765`，按 `adaptive_pilot.md` §5.1 用假 Key 跑通，再换真实端点。
- **攻击用例耗时**：基线 A 会实际执行资源耗尽攻击（外部超时终止）；可用 `--timeout 0.2` 冒烟。
- **Mock 数字被误当结论**：`metadata.json` 的 `integration_status` 与 `LIMITATIONS.txt` 已标注；报告必须写明 Mock/A30 未合入。
- **数据库被覆盖**：`init_benchmark_db.py` 会确定性重建，测试与实验均使用该文件；请勿手工修改。

## 6. 交接

- **A**：A30/A31 合入后替换 Group C 的评测循环与 trace；B 的判分/指标/数据集无需改动。
- **C**：使用 `docs/evaluation/tables/` 的字段说明与样例 CSV；正式实验完成后替换为同结构数据。
- **B**：Prompt、修复边界、数据集与评测口径由 B 维护；改动后需重跑 E1/E2。