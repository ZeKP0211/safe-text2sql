# A31 Trace → 成本敏感动作策略（B 轨创新点）

- 状态：v2（execution-shape verifier）完成；BIRD 199 题真实采集，196 题可升级，5 折 GroupKFold(db_id)。
- 代码：`backend/tests/eval/shape_policy.py`、`execution_shape.py`、`test_shape_policy.py`、`test_execution_shape.py`
- 数据：`docs/evaluation/policy/bird_traces.jsonl`（弱模型采集）、`bird_think.jsonl`（strong thinking 配对）、`bird_traces_shape.jsonl`（附加执行形状特征，均被 `.gitignore` 排除）
- 报告：`docs/evaluation/policy/shape_report.{json,md}`、`shape_pareto.{csv,json}`

## 1. 结论先行

| 策略 | 正确 | 准确率 | 95% CI | 平均成本 | 升级次数 |
|---|---:|---:|---|---:|---:|
| weak（DeepSeek-V4.1-Flash） | 95/196 | 48.5% | [41.6, 55.4] | 885 | 0 |
| strong-off（Qwen4-Max，thinking off） | 118/196 | 60.2% | [53.2, 66.8] | 9,118 | 196 |
| strong-thinking（Qwen4-Max，thinking on） | 121/196 | 61.7% | [54.8, 68.3] | 10,881 | 196 |
| **shape policy（λ=.005）** | **119/196** | **60.7%** | **[53.7, 67.3]** | **6,173** | **83 think** |
| oracle（weak/off/think） | 131/196 | 66.8% | [60.0, 73.1] | 2,739 | 36 |

- 相对 always-strong-off：**多 1 题、成本低 32%**；相对 always-strong-thinking：**少 2 题、成本低 43%**。
- 配对检验：vs strong-off 为 +12/−11（McNemar p=1.0），vs strong-thinking 为 +4/−6（p=0.75）。**准确率差异不显著**；可辩护的结论是“同准确率档位下的成本 Pareto 改进”，不是“显著超过 strong”。
- 这一版相对 v1（103/196、成本 6,991）提升 16 题，且成本更低。

## 2. 为什么 v1 达不到论文效果

v1 的标签是 `strong_help = strong_correct and not weak_correct`，用 10 个 SQL/Schema 统计特征训练 depth-2 决策树。199 题上：

- help 只有 30/196 = 15.3%，hurt 7/196 = 3.6%；
- v1 在 110 次升级中只抓到 **13 help / 5 hurt**；同预算随机升级的期望是 **16.8 help / 3.9 hurt**——**v1 比随机还差**；
- 所有 10 个特征与 help 的相关系数都接近 0（最大 |ρ|≈0.18），GroupCV AUC≈0.58；
- 55 题时“router 打平 strong”是 5 个 help 的小样本噪声，不能作为能力结论。

更根本的上限：always-strong 已经拿到 118，oracle 只有 125（v1 动作集）/131（v2 动作集）。**路由相对 always-strong 的可提升空间只有 7–13 题**；论文里的“用 30% 成本达到 strong 质量”需要 strong 与 weak 有 20–30pp 的差距，而这里只有 11.6pp（off）/15pp（think）。在 199 题、11 库上，任何 router 都不可能凭 SQL/Schema 统计稳定找到这 30 个 help。

## 3. v2 的两个改动

### 3.1 标签改成 weak_wrong

应预测的是“weak 错了”（101/196 = 51.5%），而不是“strong 能救”（15.3%）。若完美识别 weak_wrong 并全部升级，准确率达到 oracle 125–131，且只升级约一半题目。GroupCV 下 weak_wrong 的可学习性明显更高。

### 3.2 观测改成 execution-shape verifier

不跑第二次 probe（probe 成本 887 tokens/题，且 agreement 与 help 负相关），只执行初始弱 SQL，然后用确定性规则检查“执行结果形状是否符合问题意图”：

- 结果形状：行数/列数、distinct 比例、重复行、NULL 比例、常数列、排序性、数值/文本/年份/百分比比例；
- 意图匹配：how many / average / total / max / min / list / top-N / yes-no / year / percentage / per-group / order / limit / compare / set-op；
- SQL-结果一致性：COUNT/AVG 却多行、GROUP BY 无聚合、LIMIT 为空、DISTINCT 仍有重复、聚合却多行等；
- 列名/值是否出现在问题中。

这些特征把 GroupCV AUC 从约 0.58 提到约 0.78；分类器为 `RandomForestClassifier(max_depth=4, min_samples_leaf=6, n_estimators=500, class_weight=balanced)`。去掉 timing/token 字段（`*_ms`、`trace*`、`tokens`）后为最终 compact 版本，减少跨库噪声。

### 3.3 升级动作改为 thinking

同一批 196 题上，strong 开 thinking 相对关闭是 123 vs 118（199 题口径；196 题上 121 vs 118），净 +5 题、成本 +22%。策略在升级时调用 thinking；是否升级由 weak_wrong 分类器决定。

### 3.4 训练与成本

- 5 折 `GroupKFold(db_id)`，阈值在每折训练集上按 `accuracy - λ · cost / mean_initial_tokens` 选择；
- 成本单位：weak token×1 + strong token×10；`λ=0.005` 为主结果；
- 观测成本只计初始弱调用（不再计 probe）。

## 4. Pareto（compact + thinking）

| cost_weight | 正确 | 准确率 | 平均成本 | 动作 |
|---|---:|---:|---:|---|
| 0.0 | 120/196 | 61.2% | 9,621 | think 149 / accept 47 |
| 0.002 | 119/196 | 60.7% | 8,450 | think 123 / accept 73 |
| **0.005 / 0.01** | **119/196** | **60.7%** | **6,173** | **think 83 / accept 113** |
| 0.02 | 112/196 | 57.1% | 5,381 | think 66 / accept 130 |
| weak（参考） | 95/196 | 48.5% | 885 | accept 196 |
| strong-off（参考） | 118/196 | 60.2% | 9,118 | — |
| strong-thinking（参考） | 121/196 | 61.7% | 10,881 | — |

λ=0 的 120/9,621 仍比 always-strong-thinking 便宜 12%，且比 strong-off 多 2 题；λ=0.005 是“同准确率、成本低 32%”的点。

补充：两阶段 gate（先 weak_wrong 粗筛，再 help 分类器）在探索中可到 **114/196、成本 3,316** 的更低成本点，但比单阶段少 5 题且实现更复杂，未纳入主结果。

## 5. 失败/负结果（同样重要）

- **通用 strong verifier/repair**：让 strong 看弱 SQL + 执行结果后 KEEP 或修正，12 题分层试点只有 4/12，低于 weak 5/12 和 strong 7/12；它把错的 KEEP、把对的改错，符合 Huang et al. “无外部真值的自纠错会降分”。
- **shape-guided strong retry**：只对 105 个被 shape checker 标出的 strong 输出做一次“带具体违规原因的 KEEP/fix”。60 题试点（40 错 + 20 对）净修 +4（5 fixes / 1 break），但平均额外成本 17.6k，单位修复成本远高于直接升级，**不纳入策略**。
- **schema linking 漏表**：196 题中仅 10 题的 gold 表被 top-6 linking 漏掉；不是 strong 错误的主因（76 个 strong 错误中约 6 个）。
- **模型能力**：`GET /models` 显示同一 endpoint 还有 `deepseek-v4-pro`、`deepseek-v4-pro-0813`、`glm-5.4`、`qwen3.8-max` 等。40 题分层对比已启动但因 BIRD gold 执行慢（部分题 30s 超时）未完成；这是下一步最可能提升上限的方向。

## 6. 为什么仍不是“论文级”结果

- oracle 131 vs strong-thinking 121：路由相对最强单动作只剩 **10 题**空间；shape policy 119，差 12 题。
- 83 次 thinking 调用中仍有大量 both_wrong（strong 本身也错）；这是成本的主要浪费，不是 router 能解决的。
- 196 题 / 11 库，GroupCV 每折仅 2–3 个库；weak_wrong 的 AUC 0.78 已是这组特征的上限附近。
- 要接近论文的“30% 成本 ≈ strong 质量”，需要同时满足：更大的模型能力差（当前 weak→strong 仅 +23 题）、更强的语义 verifier（当前确定性 shape + 树模型）、以及 500–1000 题级训练数据。

## 7. 复现

```bash
# 1) 给已有 trace 附加执行形状特征（本地执行，无 API）
python -m backend.tests.eval.shape_policy enrich \
    --data docs/evaluation/policy/bird_traces.jsonl \
    --bird-dir data/bird \
    --out docs/evaluation/policy/bird_traces_shape.jsonl

# 2) 训练 + GroupCV 报告（需要 bird_think.jsonl）
python -m backend.tests.eval.shape_policy train \
    --data docs/evaluation/policy/bird_traces_shape.jsonl \
    --think docs/evaluation/policy/bird_think.jsonl \
    --out docs/evaluation/policy --cost-weight 0.005 --compact

# 3) 成本权重 Pareto
python -m backend.tests.eval.shape_policy sweep \
    --data docs/evaluation/policy/bird_traces_shape.jsonl \
    --think docs/evaluation/policy/bird_think.jsonl \
    --out docs/evaluation/policy --compact
```

依赖：`pip install -r backend/tests/eval/requirements-policy.txt`（scikit-learn/numpy/scipy）。

## 8. 局限

- 离线 counterfactual replay：真实部署只执行被选动作，阈值漂移需要在线校准。
- 成本是 token 单位与 10× 价格假设，不是美元账单；thinking 的 token 计价需按实际价目表换算。
- 本地 judge 按列位置/行多重集比较，未完全对齐 BIRD 官方 EX。
- strong-thinking 只采集了 199 题；模型对比未完成，不能声称已选到最优 strong。