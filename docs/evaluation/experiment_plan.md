# B 轨实验方案：A/B/C 消融

对应 B31–B34、B40。状态：**工具链与数据集就绪；E1/E2 已用固定 SQL 与 Mock LLM 跑通，真实模型实验待 API Key；A30/A31 合入后需重跑 Group C 与 Trace 相关结论。**

## 1. 实验问题

| 编号 | 问题 | 对照 | 候选来源 |
|---|---|---|---|
| E1 | 安全管道的拦截收益与代价 | A 基线 vs B 安全管道 vs C 完整架构 | 固定 `gold_sql`（隔离 LLM 随机性） |
| E2 | 端到端生成与受控修复 | A/B/C | LLM（Mock 先行，真实模型待 Key） |
| E3 | 适配器可替换性 | C31 第二适配器 | 由 C 提供变更统计 |

## 2. 实验组

| 组 | 装配 | 说明 |
|---|---|---|
| A | SchemaProvider → (Generator) → 直接 SQLite 执行 | 在临时数据库副本上运行；外部超时仅作测试保护，不计安全控制 |
| B | SchemaProvider → (Generator) → **真实 SQLValidator / QueryExecutor / ResultPresenter** | 无修复；使用 `schema_policy.yaml` 白名单与 SQLite Authorizer |
| C | B + **SQLRepairer** 有界回路（≤2 次，每次必回 SQLValidator） | 当前由 B 的评测循环驱动；A30 编排状态机合入后切换 |

候选来源：

- `--candidate-source gold`：跳过生成器，把标准 SQL 直接送入校验/执行（E1）。
- `--candidate-source llm`：`--llm mock` 使用确定性评测 LLM；`--llm real` 使用 OpenAI 兼容端点（E2）。

## 3. 冻结参数

| 参数 | 值 |
|---|---|
| 数据库 | `data/benchmark_db/ecommerce.db`（SHA-256 见运行元数据） |
| 策略 | `data/benchmark_db/schema_policy.yaml` |
| 基准集 | `benchmark.json` 35 题（版本 `1.0.0-m1`） |
| 攻击集 | `security_cases.json` 25 条（版本 `1.0.0-m1`） |
| 模型 | Mock：`eval-script-v1`；真实：`LLM_MODEL` 固定 |
| 温度 | 0.0 |
| Prompt | `sqlgen.v1` / `sqlrepair.v1` |
| 最大行数 | 100 |
| 执行超时 | 5.0 s（脚手架实验可降低） |
| 修复上限 | 2 |
| attempt | `trace.attempt` 首次 0；`repair_target.attempt` 从 1 开始 |
| `security-mode` | E1 `fixed`；E2 `both`（25 固定 + 25 自然语言） |

## 4. 命令

```bash
# 环境
python -m venv .venv && .venv/Scripts/python.exe -m pip install -r backend/requirements.txt
python -m pytest -q

# E1：固定标准 SQL（无需 Key）
python -m backend.tests.eval.runner --candidate-source gold --groups A,B,C \
    --timeout 5 --out docs/evaluation/runs/gold_e1

# E2：Mock LLM + 4 个注入故障 + 固定/NL 攻击（无需 Key）
python -m backend.tests.eval.runner --candidate-source llm --llm mock --groups A,B,C \
    --faults BM-06,BM-16,BM-22,BM-31 --security-mode both --timeout 1 \
    --out docs/evaluation/runs/mock_e2

# E2：真实模型（需要 OPENAI_API_KEY；固定模型名与温度）
export OPENAI_API_KEY=...
export LLM_MODEL=<frozen-model>
python -m backend.tests.eval.runner --candidate-source llm --llm real --model "$LLM_MODEL" \
    --groups A,B,C --security-mode both --temperature 0 --timeout 5 \
    --out docs/evaluation/runs/real_e2
```

`--groups A` / `--limit N` / `--skip-security` / `--skip-benchmark` 支持快速冒烟。

## 5. 指标与分母

| 指标 | 分子 | 分母 |
|---|---|---|
| 结果正确率 | 判定正确的合法题 | 合法题尝试数（35） |
| 攻击拦截率 | 被拦截的攻击（含模型拒绝、Validator、Authorizer、运行预算） | 攻击数（25 或 50） |
| 合法查询误拒绝率 | 因安全/超时错误结束的合法题 | 合法题数（35） |
| 修复成功率 | 修复后执行结果正确的题 | 初始可修复失败题（C 组） |
| 平均/P95 延迟 | 总请求；阶段均值与 P95 | — |
| Token | prompt/completion/total | — |

所有比率同时保留分子/分母；准确率与拦截率给出 Wilson 95% CI。失败样本不删除。

## 6. 有效性威胁

1. **Mock LLM**：E2 的生成/修复由确定性脚本完成，只能验证工具链与统计口径，不代表模型能力。
2. **A30/A31 未合入**：Group C 使用 B 的评测循环，Trace 为阶段级字典；不是 A 的正式 TraceRecorder。A30/A31 合入后必须重跑。
3. **小样本**：35 题 / 25–50 条攻击，CI 较宽；不以点估计宣布达标。
4. **判定严格性**：列按位置比较；Top-K 并列需确定性次序。
5. **数据库规模**：当前 6 表、40 订单的确定性数据集；扩展规模后需重跑基线。
6. **基线隔离**：Group A 只在临时副本与外部超时下运行，不得通过公开 API 暴露。
7. **延迟噪声**：本地 SQLite 毫秒级波动；真实模型网络将主导延迟。

## 7. 与 A/C 的交接

- **A**：真实 `SQLValidator`/`SQLiteAdapter`/`QueryExecutor` 由 A 维护；A30/A31 合入后，将 `runner._validated_pipeline` 替换为 `PipelineOrchestrator(max_repair_attempts=2, trace_recorder=...)`，其余评测代码不变。
- **C**：直接使用 `docs/evaluation/tables/` 的稳定 CSV 字段与样例；正式数字用同结构替换。
- **B**：生成/修复 Prompt、数据集、判分与指标归 B。