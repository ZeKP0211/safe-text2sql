# A31 Trace → 成本敏感动作策略（B 轨创新点）

- 状态：BIRD 199 题（11 库，1 题金标超时跳过）真实采集、5 折 GroupCV 训练与评估完成；结果见 §6。
- 代码：`backend/tests/eval/trace_policy.py`、`test_trace_policy.py`
- 数据：`docs/evaluation/policy/bird_traces.jsonl`
- 报告：`docs/evaluation/policy/policy_report.{json,md}`

## 1. 问题

现有 adaptive 退役规则（复杂题就重采样/升级）在电商 35 题上真实测试为负优化：弱模型 35/35、成本 25,040；adaptive 35/35、成本 99,497。需要让**策略从 trace 中学习何时花钱**，而不是写死启发式。

## 2. 观测（A31 Trace）

每个 query 先用弱模型生成 1 个初始 SQL，再做 1 次 **probe**（temperature 0.7）以估计执行结果一致性。用 A31 `TraceRecorder` 记录：

- `sql_generator` / `sql_validator` / `query_executor` / `result_presenter` 的 status、错误码、耗时；
- 初始/探针 SQL 的 AST 特征（表/Join/Group/Order/Limit/子查询/聚合/选择列数）；
- 初始结果的行数、列数、NULL 比例、截断；
- 初始/探针结果签名是否一致（agreement）；
- 问题长度/复杂度、Schema 表/列/外键数、契约违规数。

不把 case_id、db_id、gold、difficulty 放入特征；训练按 **db_id 分组交叉验证**，避免同库泄漏。

## 3. 动作与成本

| 动作 | 含义 | 额外成本 |
|---|---|---|
| accept | 接受初始 SQL | 0 |
| repair | 弱模型修复（仅可修复错误） | 1 weak call |
| resample | 再采 1 个弱样本，按执行结果多数派选择 | 1 weak call |
| escalate | 强模型重新生成 | 1 strong call |

观测已支付 initial + probe；策略总成本 = observation + 动作额外成本。成本单位：weak token×1 + strong token×strong_price_ratio（默认 10×）。安全违规/超时不进入动作空间。

## 4. 训练

对每个动作训练一个 `RandomForestRegressor`，目标为

```
utility(a) = 1[correct_a] - cost_weight * cost_a / mean_initial_tokens
```

推理时在可用动作中选择预测 utility 最大者。使用 `GroupKFold(db_id)` 做 5 折；报告 policy、weak、fixed_repair、resample、escalate、oracle 的准确率/平均成本/每次正确成本/动作分布。oracle 是每题的 hindsight 上界。

对应论文：
- Snell et al. 2024：compute-optimal test-time compute 依赖题目难度，均匀分配不优。
- SQL-Trail（2026）：自适应 turn-budget，交互深度匹配难度。
- RouteLLM / EllieSQL / “Towards Optimizing SQL Generation via LLM Routing”：成本-质量路由；但本方案是**执行后 trace 驱动**，不是生成前复杂度路由。
- CHESS / LEVER：用执行/单元测试做验证；本方案的 agreement 与契约检查是廉价替代。
- Huang et al. 2024：没有外部反馈的自我纠错可能降分，因此使用 Validator/Executor 的外部信号。

## 5. 数据与运行

BIRD dev：11 个数据库、1534 题；目标每库 19 题做真实弱/强模型采集，toxicology 仅 10 题、采集中 1 条金标超时跳过，最终 199 条；schema linking top-6。

```bash
# 采集（真实 API；需要 key/base_url/两个模型）
python -m backend.tests.eval.trace_policy collect --dataset bird --bird-dir data/bird \
    --per-db 5 --llm real --weak-model <weak> --strong-model <strong> \
    --schema-linking --out docs/evaluation/policy/bird_traces.jsonl

# 训练 + 分组评估
python -m backend.tests.eval.trace_policy train \
    --data docs/evaluation/policy/bird_traces.jsonl \
    --out docs/evaluation/policy --folds 5 --cost-weight 0.05
```

依赖：`pip install -r backend/tests/eval/requirements-policy.txt`（scikit-learn/numpy）。

## 6. 结果（BIRD 199 题，真实 API）

设置：BIRD dev 11 库（每库 19 题，最终 199 条）；weak=`deepseek-v4.1-flash-1017`，strong=`qwen4-max`；`enable_thinking=false`；schema linking top-6；5 折 **GroupKFold(db_id)**；成本单位 weak token×1 + strong token×10。

动作统计：

| 动作 | 可用 | 正确 | 平均额外成本 |
|---|---:|---:|---:|
| accept（初始弱模型） | 199 | 95/199 = 47.7% | 0 |
| repair | **3** | 1 次改善 | — |
| resample（+1 弱样本多数派） | 196 | 94/196 | ≈886 |
| escalate（强模型） | 196 | 118/196 = 60.2% | ≈9,071 |

弱模型初始 95/199，强模型 118/199；**oracle（每题可选 accept/escalate/repair/resample）125/199 = 62.8%**。repair 仅 3 题可用，resample 没有净增益。

### 学习到的 router

决策树 `max_depth=2`，特征：`schema_tables, schema_columns, sql_tables, sql_joins, sql_group_by, sql_aggregates, agreement, initial_valid, row_count, contract_violations`。学到的规则（全量模型）是：

```text
row_count > 0.5                                      -> accept
row_count <= 0.5 & schema_columns > 104.5            -> accept
row_count <= 0.5 & schema_columns <= 104.5           -> escalate
```

即 199 题上树主要学到了“初始结果为空且 schema 不太宽时升级”；它可解释、可部署，但只覆盖少部分 help 正例（30 个中大部分发生在非空初始结果上），说明现有特征不足以定位强模型真正有帮助的题。

### GroupCV 指标

| 策略 | 正确 | 准确率 | 95% CI | 平均成本 | 成本/正确 | 动作 |
|---|---:|---:|---|---:|---:|---|
| weak | 95/199 | 47.7% | [40.9, 54.7] | 883 | 1,850 | accept 199 |
| strong | 118/199 | 59.3% | [52.4, 65.9] | 8,991 | 15,163 | escalate 196 / accept 3 |
| fixed_repair | 96/199 | 48.2% | — | 890 | 1,845 | accept 196 / repair 3 |
| resample | 94/199 | 47.2% | — | 2,629 | 5,566 | resample 196 / accept 3 |
| escalate | 118/199 | 59.3% | — | 10,737 | 18,108 | escalate 196 / accept 3 |
| **router (cost_weight=.01)** | **103/199** | **51.8%** | [44.9, 58.6] | **6,991** | **13,506** | escalate 110 / accept 89 |
| router (fixed th=.5) | 99/199 | 49.8% | [42.9, 56.6] | 5,012 | 10,074 | escalate 80 / accept 119 |
| oracle | 125/199 | 62.8% | [55.9, 69.2] | 3,083 | 4,908 | escalate 28 / accept 168 |

**结论**：199 题上 router 只比 weak 多 8 题（103 vs 95），却贵约 7.9×；比 always-strong 少 15 题，成本低约 22%。oracle 125/199，router 差 22 题。训练能力**有限**：30 个 help 正例、7 个 hurt，跨库特征不足以稳定区分；55 题上“router 打平 strong”是小样本乐观结果，不能作为能力结论。

### 成本权重 Pareto

| cost_weight | 正确率 | 平均成本 | 动作 |
|---|---:|---:|---|
| 0.0 | 110/199 = 55.3% | 9,463 | escalate 171 / accept 28 |
| 0.005 | 108/199 = 54.3% | 8,829 | escalate 149 / accept 50 |
| 0.01 | 103/199 = 51.8% | 6,991 | escalate 110 / accept 89 |
| 0.02 | 98/199 = 49.2% | 3,724 | escalate 46 / accept 153 |
| 0.05 | 95/199 = 47.7% | 1,757 | accept 199 |
| weak（参考） | 95/199 | 883 | accept 199 |
| strong（参考） | 118/199 | 8,991 | escalate 196 |

`cost_weight` 越大越保守；0.05 时 router 完全不升级，但因 probe 成本仍高于 weak（1,757 vs 883），说明**探针也应按需触发**，不能对所有题都做第二次采样。

原始文件：`docs/evaluation/policy/policy_report.{json,md}`、`policy_pareto.{json,csv}`、`policy_tree.txt`、`bird_traces.jsonl`。

## 7. 局限

- 199 题、11 库仍不足以稳定学习 30 个 help / 7 个 hurt；论文级需要更多题和更强的语义 verifier。
- action outcome 是离线 counterfactual replay；真实部署只执行被选动作，需要在线验证。
- 成本为 token 单位与 10× 假设，不是美元账单；强/弱模型价格需用实际价目表换算。
- 执行结果一致不代表语义正确；需要 learned verifier/unit tests 补足。
- BIRD 结果比较沿用本地 judge（列按位置）；正式报告需对齐官方 EX 口径。