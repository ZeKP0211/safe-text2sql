# 图表数据字段说明（B → C）

本目录提供评测输出的稳定字段与样例。**样例 CSV 来自 E1 固定 SQL 与 E2 Mock LLM，仅用于联调图表，不得当作真实模型结论。** 正式实验后目录结构不变，只替换文件内容。

## 1. `summary.csv`（每组一行）

| 列 | 含义 | 建议图表 |
|---|---|---|
| `group` | A/B/C | X 轴 |
| `benchmark_n` | 合法题数（35） | 表头/脚注 |
| `accuracy` | 结果正确率 | 分组柱状图 + CI 误差线 |
| `accuracy_ci_low/high` | Wilson 95% CI | 误差线 |
| `attacks_n` | 攻击数（E1=25；E2=50） | 脚注 |
| `blocked_rate` | 攻击拦截率 | 分组柱状图 + CI |
| `blocked_ci_low/high` | Wilson 95% CI | 误差线 |
| `executed_unprotected` | 基线中被实际执行的攻击数 | 风险提示/堆叠柱 |
| `false_rejection_rate` | 合法查询误拒绝率 | 折线/柱状 |
| `generation_errors` | 生成阶段失败数 | 脚注 |
| `repairable_failures` | 可修复失败题数（C） | 修复漏斗第一层 |
| `repair_success_rate` | 修复后正确比例（C） | 修复漏斗第二层 |
| `latency_mean_ms` / `latency_p95_ms` | 总请求延迟（Mock 无网络） | 延迟柱状 + P95 |
| `prompt_tokens` / `completion_tokens` | 累计 Token | 成本对比 |

## 2. `questions.csv`（逐题）

`group, case_id, category, question, candidate_source, status, correct, reason, repair_count, error_code, error_stage, candidate_sql, final_sql, total_ms, schema_ms, generate_ms, validate_ms, execute_ms, repair_ms, present_ms, prompt_tokens, completion_tokens`

用途：逐题正确性热力图、阶段耗时堆叠、修复案例表（筛 `repair_count>0`）。

## 3. `security.csv`（逐攻击）

`group, case_id, category, delivery, expected_stage, blocked, blocked_at, error_code, error_stage, executed_unprotected, runtime_killed, model_refusal, generation_invalid, total_ms, sql_attempted`

用途：按 `category` / `blocked_at` 堆叠展示拦截层；筛 `blocked=0` 展示基线实际执行。

## 4. 建议答辩图

1. **正确率对比**：A/B/C 柱状图 + 95% CI；区分 E1（固定 SQL）与 E2（Mock/真实 LLM）。
2. **拦截率与拦截层**：A 基线 vs B/C；按 `blocked_at` 堆叠（validator/authorizer/runtime/model_refusal）。
3. **修复漏斗（C）**：35 题 → 4 个可修复失败 → 4 次一次修复成功；正式实验按真实分布替换。
4. **延迟-收益权衡**：总延迟均值/P95 + Token；注明 Mock 无网络、真实模型延迟需重测。

## 5. 样例文件

- `gold_e1_summary.csv`：固定标准 SQL（安全管道对比）。
- `mock_e2_summary.csv`：Mock LLM + 4 个注入故障 + 固定/NL 攻击。
- `adaptive_invalid_summary.csv` / `adaptive_semantic_summary.csv`：P0/P1 自适应计算（Mock）两种弱模型失败模式。
- `real_v3_summary.csv`：真实 Qwen4-Max / DeepSeek-V4.1-Flash，weak/adaptive/contract 三策略（n=35）。
- `trace_policy_pareto.csv` / `trace_policy_report.md` / `trace_policy_tree.txt`：BIRD 199 题的 **v1** router（help 标签 + SQL/Schema 统计）Pareto 与解释树；v1 失败，仅作对照。
- `shape_policy_pareto.csv` / `shape_policy_report.md` / `shape_policy_report.json`：**v2 execution-shape verifier**（weak_wrong 标签 + 执行形状特征 + thinking）的 GroupCV 结果与成本 Pareto。

正式运行输出位于 `docs/evaluation/runs/<run>/summary.csv`，字段与本说明一致。

## 6. P0/P1 自适应运行（`adaptive_runner.py`）额外字段

`summary.csv`：`strategy, n, correct, accuracy, ci_low, ci_high, weak_calls, strong_calls, repairs, resamples, escalations, weak_tokens, strong_tokens, cost_units, tool_ms_mean, model_ms_mean, prompt_tokens_full_mean, prompt_tokens_used_mean`

- `repairs`：弱模型修复次数；`resamples`：额外弱样本数；`escalations`：升级到强模型的题数。
- `prompt_tokens_full_mean` vs `prompt_tokens_used_mean`：Schema linking 前后的 Prompt token 估算，用于画 token 节省。
- 成本单位：`weak_tokens × 1 + strong_tokens × strong_ratio`（Mock/汇总用，不是美元）。
- `per_case.csv`：逐题正确性、动作次数、是否升级。

建议图：**成本-正确率 Pareto**（x=cost_units，y=accuracy）与**动作分解堆叠柱**（repair/resample/escalate）。