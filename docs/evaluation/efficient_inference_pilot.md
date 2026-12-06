# 高效推理 pilot：FrugalGPT 级联 + 执行验证 + 一致性门控

- 日期：2026-12-06
- 定位：**作业/可行性 pilot**，不是论文结果。真实 SQLValidator/QueryExecutor；弱/强模型行为与价格是受控仿真。
- 运行：`python -m backend.tests.eval.cascade_pilot --profile both --k 3 --strong-ratio 10`
- P0/P1 的错误感知版本（修复/重采样/升级 + BIRD/schema linking）见 `adaptive_pilot.md`。
- 原始结果：`docs/evaluation/runs/cascade_pilot/`

## 1. 为什么这样选题

现有系统本身不是推理加速方法：安全校验/只读执行是 correctness 贡献，真正的成本在 LLM 调用。把论文里已经验证有效的“省钱”思路搬过来，最小可行组合是：

| 论文 | 已验证结论（原文摘要） | 本 pilot 的用法 | 差异/风险 |
|---|---|---|---|
| FrugalGPT（arXiv:2305.05176） | 级联可匹配最佳单模型（如 GPT-4）并将成本降低最高 98%，或在同成本下提升 4% 准确率 | 弱模型先答；校验/执行不通过才升级强模型 | 论文学习成本-质量评分器；这里用硬校验器代替 |
| LEVER（arXiv:2302.08468） | 用“程序 + 执行结果”训练验证器重排，code-davinci-002 上提升 4.6%–10.9% | 把 Validator/Executor 当廉价 verifier 决定是否升级 | 硬校验只能判“非法”，不能判“可执行但语义错”；LEVER 是学习型验证器 |
| Self-Consistency（arXiv:2203.11171） | 多路径采样+聚合，GSM8K +17.9% | K=3 个弱样本，执行结果全一致才接受，否则升级 | 一致不等于正确；模型系统性犯错时仍会漏 |
| Self-Debug（arXiv:2304.05128） | 用执行反馈让模型自修 | 现有 C 组的 ≤2 次修复（本 pilot 未叠加） | 修复调用也会增加成本，需与级联一起做预算 |
| CHESS（arXiv:2405.16755） | schema selection 约 +2% 准确率、token ×5 减少；BIRD 71.10% 且 LLM 调用约少 83% | 未实现，列为下一步（减少 prompt 成本） | 需要 schema 检索/选择器与真实模型 |

核心问题：**廉价 verifier 能挡住多少错误，省下多少强模型调用；挡不住的语义错误怎么办？**

## 2. 方法

```text
weak model ──SQL──> SQLValidator ──非法──> strong model
                         │
                       合法
                         ▼
                    QueryExecutor ──执行错──> strong model
                         │
                       成功
                         ▼
                   接受（不再调用强模型）
```

- `cascade`：弱模型 1 次；校验+执行通过即接受，否则强模型 1 次。
- `agreement`：弱模型采样 K=3；3 个结果都合法且执行结果签名完全一致才接受，否则强模型。
- `weak` / `strong`：单模型基线。
- 6 个 hard case：BM-15/16/17/21/26/29；其余 29 题弱模型直接正确。
- 两种弱模型失败模式：
  - **invalid**：hard case 输出错误表名 → Validator 拦截 → 可升级。
  - **semantic**：hard case 输出“可执行但漏了 status/日期过滤”的 SQL → Validator/Executor 都通过 → 级联无法发现。
- 成本单位：`weak_tokens × 1 + strong_tokens × 10`（FrugalGPT 指出不同 API 价格可差两个数量级；10× 是显式假设）。prompt token 由实际 Schema/问题 Prompt 字符数/4 估算；未计真实模型延迟。
- 正确性：真实执行结果与 gold SQL 结果集比较（`judge.py`，35 题，n/CI 一并报告）。

## 3. 结果（n=35，35 题）

### invalid（弱模型错误可被校验器发现）

| 策略 | 正确率 | 95% CI | 弱调用 | 强调用 | 成本单位 | 相对强模型 |
|---|---:|---|---:|---:|---:|---:|
| weak | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 17,819 | −90.2% |
| strong | 35/35 = 100% | [90.11, 100] | 0 | 35 | 181,030 | 0% |
| cascade | 35/35 = 100% | [90.11, 100] | 35 | 6 | 49,579 | **−72.6%** |
| agreement (K=3) | 35/35 = 100% | [90.11, 100] | 105 | 6 | 85,217 | −52.9% |

### semantic（弱模型错误“可执行但语义错”）

| 策略 | 正确率 | 95% CI | 弱调用 | 强调用 | 成本单位 | 相对强模型 |
|---|---:|---|---:|---:|---:|---:|
| weak | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 18,061 | −90.0% |
| strong | 35/35 = 100% | [90.11, 100] | 0 | 35 | 181,030 | 0% |
| cascade | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 18,061 | −90.0%（但错 6 题） |
| agreement (K=3) | 35/35 = 100% | [90.11, 100] | 105 | 6 | 86,041 | −52.5% |

### 实际工具耗时（真实校验/执行，不含模型网络）

| 策略 | invalid 均值 | semantic 均值 |
|---|---:|---:|
| weak | 3.39 ms | 3.34 ms |
| strong | 3.48 ms | 3.34 ms |
| cascade | 3.54 ms | 3.76 ms |
| agreement | 12.67 ms | 10.83 ms |

说明：agreement 每题执行 3 个候选，工具耗时约 3–4 倍；真实模型下还会叠加 3 次生成延迟。

## 4. 解读

1. **级联的收益取决于 verifier 能发现多少错误**：invalid profile 下 6 次升级把 82.86% 拉到 100%，成本比 always-strong 低 72.6%；这正是 FrugalGPT 的结论在 SQL 上的一个受控复现。
2. **硬校验器不是 LEVER**：semantic profile 下 6 个“可执行但错”的 SQL 全部漏过，级联准确率停在 82.86%，且没有触发任何升级。这与 LEVER 的动机一致：执行结果需要**学习型验证/语义判断**，仅“能跑”不够。
3. **一致性门控能兜住一部分语义错**：K=3 样本结果不一致时升级，semantic 下恢复到 100%，成本仍比 always-strong 低 52.5%；代价是 3 倍弱调用与 3–4 倍工具耗时。若模型系统性犯同一个错，agreement 也会漏（本实验通过三个不同错误变体模拟“有分歧”的情况）。
4. **这是成本优化，不是延迟加速**：cascade 的期望延迟低于 always-strong，但 agreement 反而更高；论文若写“加速”，必须同时报告 P50/P95 延迟，不能只报 token 成本。

## 5. 局限（必须写进作业/答辩）

- 弱/强模型是脚本仿真，hard case 与错误模式人为设定；**不能声称真实模型准确率或 98% 成本节省**。
- 价格比 10×、token≈字符/4 是假设；真实 API 的输入/输出单价不同。
- 未测真实模型延迟；`tool_ms` 仅 SQLite/校验开销。
- n=35、6 个 hard case，CI 很宽；没有 BIRD/Spider 规模。
- 没有学习型 router/verifier；hard case 集合是 oracle 设定，真实部署需在 dev 集上学阈值/路由。
- 没有与 CHESS 的 schema selection、Self-Debug 的修复预算联合评估。

## 6. 如果继续做成论文（按优先级）

1. **真实模型与基准**：BIRD/Spider dev，弱模型（如 Qwen2.5-0.5B/1.5B）与强模型（7B/API），固定温度；报告 accuracy–tokens–latency Pareto，n/CI。
2. **学习 verifier**：用执行结果特征训练 LEVER 式 verifier，对比“硬校验 only”与“学习 verifier”；关键指标是 semantic-error 检出率与额外强调用成本。
3. **学习 router**：不要在 hard-case 上 oracle 升级；用 FrugalGPT/RouteLLM 式评分器或置信度路由，训练/验证/测试分离。
4. **CHESS 式 schema selection**：在真实大 schema 上测 token ×5 减少与准确率变化，和级联叠加。
5. **Self-Debug 预算**：把修复调用纳入同一成本模型，比较多采样 vs 修复 vs 升级三种花钱方式。
6. **查新**：execution-guided repair/verification、LLM cascade、adaptive test-time compute 已有大量工作；需要系统检索确认差异，否则容易只是工程组合。

**结论**：作为作业 pilot，它已经能演示“FrugalGPT 级联 + 执行验证”的收益和“硬校验无法识别语义错”的关键失败模式；但目前的证据不足以支撑一篇“高效推理加速”论文，真实模型 + BIRD/Spider + 学习型 verifier/router 是必要下一步。

## 参考

- FrugalGPT: https://arxiv.org/abs/2305.05176
- LEVER: https://arxiv.org/abs/2302.08468
- Self-Consistency: https://arxiv.org/abs/2203.11171
- Self-Debug: https://arxiv.org/abs/2304.05128
- CHESS: https://arxiv.org/abs/2405.16755