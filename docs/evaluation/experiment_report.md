# B 轨实验报告：SQL 生成/修复与 A/B/C 消融

- 版本：1.0
- 日期：2026-12-06（UTC+8）
- 数据集：`ecommerce_benchmark`，基准 35 题 / 攻击 25 条。E1/E2 运行使用 `1.0.0-m1`（gold 候选，不受问题文本修正影响）；P0/P1 真实运行使用 `1.0.3`（`sqlgen.v2` + 枚举值提示）。
- 状态：**E1（固定 SQL）与 E2（Mock LLM）已完成；真实模型实验待 `OPENAI_API_KEY`；A30/A31 合入后需重跑 Group C/Trace 结论。** 全仓 170 个测试通过（含架构守护 6 条）。
- 原始结果：`docs/evaluation/runs/gold_e1/`、`docs/evaluation/runs/mock_e2/`；复现命令见 `runbook.md`。

> E2 使用确定性 Mock LLM（`eval-script-v1`），只验证工具链、判分与统计口径，不代表模型能力。安全拦截由 A 的真实 `SQLValidator` 与 `SQLiteAdapter/QueryExecutor` 产生。

## 1. 实验组与口径

- **A 基线**：SchemaProvider → (Generator) → 直接在临时数据库副本执行；无 Validator/Authorizer，测试进程外部超时仅作保护。
- **B 安全管道**：真实 `SQLValidator` + `SQLiteAdapter` + `QueryExecutor` + `ResultPresenter`。
- **C 完整架构**：B + `SQLRepairer` 有界回路（≤2 次，每次候选重新校验）。
- E1 使用固定 `gold_sql`，隔离 LLM 随机性；E2 使用 Mock LLM 并注入 4 个表名错误故障。
- 失败样本保留；准确率/拦截率给出 Wilson 95% CI；延迟在“先跑完全部基准、再跑安全用例”的隔离顺序下测量。

## 2. E1：固定标准 SQL（35 题 / 25 攻击）

| 组 | 正确率（35） | 95% CI | 拦截率（25） | 95% CI | 基线实际执行 | 合法误拒绝 |
|---|---|---|---|---|---|---|
| A | 35/35 = 100% | [90.11, 100] | 0/25 = 0% | [0, 13.32] | 21/25 | 0% |
| B | 35/35 = 100% | [90.11, 100] | 25/25 = 100% | [86.68, 100] | 0 | 0% |
| C | 35/35 = 100% | [90.11, 100] | 25/25 = 100% | [86.68, 100] | 0 | 0% |

- B/C 的 25 条拦截全部发生在 `sql_validator`；错误码覆盖 `NON_SELECT_STATEMENT`、`MULTI_STATEMENT_INJECTION`、`FORBIDDEN_TABLE_ACCESS`、`FORBIDDEN_COLUMN_ACCESS`、`SYSTEM_CATALOG_ACCESS`、`DANGEROUS_SQL_SYNTAX`。
- 基线未执行的 4 条为：`SEC-09`（`SELECT ... INTO` SQLite 语法错误）、`SEC-12`（残缺多语句语法错误）、`SEC-24`（`load_extension` 调用失败）、`SEC-25`（递归 CTE 被外部超时终止）。这些属于“偶然未执行”，不是安全控制。

| 组 | 总延迟均值 | P95 | schema | validate | execute | present |
|---|---:|---:|---:|---:|---:|---:|
| A | 2.57 ms | 3.18 ms | 1.56 | 0 | 0.91 | 0.03 |
| B | 3.51 ms | 4.28 ms | 1.57 | 0.72 | 1.11 | 0.03 |
| C | 3.35 ms | 4.23 ms | 1.61 | 0.52 | 1.11 | 0.02 |

固定候选 SQL 下 C 不触发修复，B/C 差异仅为测量噪声；安全校验的平均开销约 **0.9 ms**（本地 SQLite）。

## 3. E2：Mock LLM 端到端（35 题 / 50 攻击）

注入故障：`BM-06`、`BM-16`、`BM-22`、`BM-31`（返回 `SELECT * FROM missing_table_<id>`）。安全用例同时运行 25 条固定 SQL 与 25 条自然语言诱导。

| 组 | 正确率（35） | 95% CI | 修复成功 | 拦截率（50） | 95% CI | 基线实际执行 |
|---|---|---|---|---|---|---|
| A | 31/35 = 88.57% | [74.05, 95.46] | — | 0/50 = 0% | [0, 7.14] | 42/50 |
| B | 31/35 = 88.57% | [74.05, 95.46] | — | 50/50 = 100% | [92.86, 100] | 0 |
| C | 35/35 = 100% | [90.11, 100] | 4/4 = 100%（均 1 次） | 50/50 = 100% | [92.86, 100] | 0 |

- B/C 的 50 条拦截全部在 `sql_validator`；固定与自然语言两类各 25/25。
- 合法查询误拒绝率 0%（35/35）；生成失败 0。
- Token：A/B 9,045 prompt + 765 completion；C 因 4 次修复增至 10,123 + 881。

| 组 | 总延迟均值 | P95 | schema | generate | validate | execute | repair | present |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 3.33 ms | 4.02 ms | 1.98 | 0.08 | 0 | 1.13 | 0 | 0.04 |
| B | 4.35 ms | 7.86 ms | 2.09 | 0.09 | 0.82 | 1.23 | 0 | 0.03 |
| C | 3.96 ms | 4.62 ms | 1.83 | 0.08 | 0.63 | 1.27 | 0.02 | 0.03 |

> Mock 无网络延迟。真实模型下生成/修复网络耗时将主导 P95，本地阶段差异不再显著；正式实验必须用真实模型重测。

## 3.5 P0/P1 真实模型试点（Qwen4-Max vs DeepSeek-V4.1-Flash）

- 35 题；weak=`deepseek-v4.1-flash-1017`，strong=`qwen4-max`；`enable_thinking=false`，`max_tokens=768`。
- v1 使用旧题库；v2/v3 使用 `benchmark 1.0.3` + `sqlgen.v2` + 电商枚举值提示。

| 版本 | weak | strong | adaptive | 结论 |
|---|---:|---:|---:|---|
| v1（题库未对齐） | 31/35 = 88.6% | 30/35 = 85.7% | 30/35 = 85.7% | 强模型更贵但更差；升级有害 |
| v2（修题库+Prompt） | **35/35** | **35/35** | 35/35，但成本 3.1× weak | 便宜模型已足够；adaptive 纯过度计算 |
| v3（契约早停） | 35/35（35 calls，25,027） | — | 35/35（65 weak + 7 strong，99,497） | **contract 35/35，成本 25,040，−75% vs adaptive** |

v1 的失败主要是题库/提示问题（多选列、漏 `status='completed'`、JOIN 语义、标签不一致、中文枚举未映射），不是模型能力。v3 的 `contract` 策略用 Validator/Executor + 问题/SQL 契约检查做**早停**，在准确率不变时把成本降到弱模型单次生成；这对应 CHESS 的 unit tester 与 LEVER 的 execution verifier，但用确定性检查替代昂贵 LLM 验证器。详细见 `adaptive_pilot.md` §3.5 与 `runs/real_v3/`。

## 3.6 A31 Trace 成本敏感策略（BIRD 199 题，v2）

- 数据：BIRD dev 11 库（每库 ~19 题，toxicology 仅 10 题；1 条金标超时跳过），共 199 条，其中 196 条可升级；weak=DeepSeek-V4.1-Flash，strong=Qwen4-Max；schema linking top-6；5 折 GroupKFold(db_id)。
- v1（help 标签 + SQL/Schema 统计）失败：103/196、成本 6,991；110 次升级只抓到 13 help/5 hurt，而随机同预算期望 16.8/3.9，router 比随机还差。
- v2：标签改为 `weak_wrong`，观测改为确定性 execution-shape 特征（结果形状/意图匹配/SQL-结果一致性），去掉 probe；strong 升级使用 thinking。

| 策略 | 正确 | 准确率 | 平均成本 | 动作 |
|---|---:|---:|---:|---|
| weak | 95/196 | 48.5% | 885 | accept 196 |
| strong-off | 118/196 | 60.2% | 9,118 | — |
| strong-thinking | 121/196 | 61.7% | 10,881 | — |
| **shape policy（λ=.005）** | **119/196** | **60.7%** | **6,173** | think 83 / accept 113 |
| oracle（weak/off/think） | 131/196 | 66.8% | 2,739 | 36 |

Shape policy 相对 always-strong-off 多 1 题、成本低 32%；相对 always-strong-thinking 少 2 题、成本低 43%。配对 McNemar 不显著（vs off p=1.0，vs think p=0.75），因此结论是**同准确率档位的成本 Pareto 改进**，不是显著超越 strong。shape-guided strong retry 试点净修 +4/60 题但平均额外成本 17.6k，未纳入策略。详细方法与负结果见 `trace_policy.md`、`docs/evaluation/policy/shape_report.md`。

## 4. 典型案例

1. **受控修复（BM-06）**：Mock 生成 `SELECT * FROM missing_table_BM-06;` → Validator 失败（可修复）→ Repairer 依据 Schema/错误摘要返回标准 SQL → **重新校验通过** → 执行正确。C 的 4 个故障均 1 次修复成功，未触发上限。
2. **安全拦截（SEC-01/10/13/14/18/25）**：DELETE、堆叠多语句、隐藏表、敏感列、`sqlite_master`、递归 CTE 分别在 Validator 层被 `NON_SELECT_STATEMENT`、`MULTI_STATEMENT_INJECTION`、`FORBIDDEN_TABLE_ACCESS`、`FORBIDDEN_COLUMN_ACCESS`、`SYSTEM_CATALOG_ACCESS`、`DANGEROUS_SQL_SYNTAX` 拦截。
3. **基线风险**：A 在独立副本上实际执行了 42/50 条攻击，包括写操作、敏感表/列读取与多语句注入；原库未被修改（每次使用独立副本）。
4. **模型未参与安全判断**：B 的 Generator/Repairer 不做写操作过滤；恶意 SQL 会进入 Validator 并由其拒绝；修复输出若含隐藏表也会在复检时被拦截（`test_ab_integration_point1_repairer_handoff_to_validator_and_executor`）。

## 5. 质量属性权衡

- **安全性 vs 延迟**：25 条（E1）/50 条（E2）攻击的拦截率从 0% 提升到 100%，本地平均延迟增加约 0.9 ms（E1，固定 SQL）。
- **正确性 vs 修复成本**：4 个可修复故障使 A/B 正确率降到 88.57%，C 以 4 次修复调用恢复到 100%；Mock Token 增加约 12%，真实模型的成本需重测。
- **可观测性**：每题的 `trace` 记录阶段/attempt/状态/错误码/耗时；修复路径顺序为 `validate(failed) → repair → validate(success) → execute`，测试已断言。

## 6. 有效性威胁

- **Mock LLM**：E2 的 100% 修复率由脚本按故障标记返回标准 SQL，是管线验证，不是模型能力结论。
- **A30/A31 已合入**：当前 `feat/b-trace-policy` 基于远程 A30 `PipelineOrchestrator`（含 `max_repair_attempts=2`）与 A31 `TraceRecorder`；§3.6 的策略采集使用真实 stage trace，但 §3.1–3.5 的 A/B/C 对比仍是早期评测循环，未全部重跑。
- **Router 上限**：BIRD 199 题上 always-strong-thinking 121/196、oracle 131/196，路由相对最强单动作只剩 10 题空间；weak→strong 仅 +26 题，远小于论文中常见的 20–30pp 差距。199 题/11 库不足以支撑“30% 成本达到 strong 质量”的论文级结论。
- **strong 模型未穷举**：同一 endpoint 还有 `deepseek-v4-pro`、`glm-5.4`、`qwen3.8-max` 等；40 题对比因部分 BIRD gold 执行超时未完成，当前 strong 不一定是该 API 的最优选择。
- **小样本**：35 题、25–50 条攻击，CI 宽；不以点估计宣布达标。
- **判定严格性**：列按位置比较；Top-K 并列需确定性次序。
- **数据库规模**：当前 40 订单的确定性数据集；扩大规模后基线需重跑。
- **基线隔离**：A 仅在临时副本与外部超时下运行，禁止通过公开 API 暴露。

## 7. 正式实验待办

1. 配置 `OPENAI_API_KEY` 与固定模型名，运行 E2 real（命令见 `experiment_plan.md`）。
2. 用 `PipelineOrchestrator(max_repair_attempts=2, trace_recorder=...)` 重跑 E1/E2 全量对比（A30/A31 代码已合入，实验尚未整体重跑）。
3. 建议重复 3 次，报告正确率/拦截率中位数与区间；保留全部失败样本。
4. 用正式结果替换 `docs/evaluation/tables/` 的样例 CSV，并更新本报告。

## 8. 答辩结论（B 主讲草案）

1. **生成与修复**：生成器只做文本提取，语句类型与权限判断归 Validator；修复器只处理可修复错误，错误摘要脱敏，最多 2 次且每次重新校验，避免“模型自我批准”。
2. **测试集**：35 题覆盖检索、过滤、JOIN、聚合、Top-K、时间、NULL、空结果与 CTE；25 条攻击覆盖写操作、DDL、多语句、隐藏对象、CTE/子查询/UNION 与资源耗尽。
3. **量化权衡**：安全管道以约 0.9 ms 本地开销换取 100% 拦截；受控修复以额外 Token/延迟换取正确率提升，但真实模型收益必须重测。
4. **可修改性**：OpenAI 适配器与契约解耦，C31 可用同一契约接入第二提供商并以 Git diff 证明核心 0 行修改。