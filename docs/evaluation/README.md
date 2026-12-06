# B 轨交付索引（AI 链路与评测）

成员 B 的交付：SchemaProvider、SQLGenerator、SQLRepairer、OpenAILLMAdapter、电商业务库、基准/攻击集、A/B/C 消融评测工具、ADR-04 与实验文档。

## 代码

| 交付 | 路径 |
|---|---|
| LLM 适配器 | `backend/adapters/llm/openai_adapter.py` |
| Schema 上下文 | `backend/stages/schema_provider.py` |
| SQL 生成 | `backend/stages/generator.py`（`sqlgen.v2`） |
| SQL 修复 | `backend/stages/repairer.py`（`sqlrepair.v1`，B30 加固） |
| 业务库 | `data/benchmark_db/` |
| 基准/攻击集 | `backend/tests/eval/{benchmark,security_cases}.json` |
| 判分 / 指标 / 运行器 / Mock LLM | `backend/tests/eval/{judge,metrics,runner,mock_llm}.py` |
| 单测 | `backend/tests/ai/`、`backend/tests/eval/test_*.py` |

## 文档

| 文档 | 内容 |
|---|---|
| `docs/adr/ADR-04.md` | Adapter 抽象、DIP、可替换性与 Mock 测试 |
| `docs/llm_io_spec.md` | B00：阶段 I/O、返回解析、桩响应 |
| `docs/evaluation/datasets.md` | 35 题基准与 25 条攻击的覆盖、判定与口径 |
| `docs/evaluation/experiment_plan.md` | E1/E2 定义、冻结参数、指标、威胁与 A30/A31 交接 |
| `docs/evaluation/experiment_report.md` | E1/E2 结果、案例、权衡与正式实验待办 |
| `docs/evaluation/efficient_inference_pilot.md` | 高效推理 pilot：FrugalGPT 级联 + 执行验证 + 一致性门控（受控仿真） |
| `docs/evaluation/adaptive_pilot.md` | **P0/P1**：错误感知自适应计算（修复/重采样/升级）、BIRD 加载器、Schema linking |
| `docs/evaluation/trace_policy.md` | **A31 Trace → 成本敏感动作策略**（BIRD，GroupKFold，离线 counterfactual 评估） |
| `docs/evaluation/runbook.md` | 环境、命令、输出字段与故障排查 |
| `docs/evaluation/tables/` | 给 C 的稳定 CSV 字段与样例 |

## 状态

- 已完成：B30 修复器加固；B31–B33 评测工具链；B34 阶段级修复回路联调；B40 E1/E2（Mock）；B41–B43 文档/CSV。
- 附加：高效推理 pilot（FrugalGPT 级联 + 执行验证），见 `efficient_inference_pilot.md`；弱/强模型为受控仿真。
- P0/P1 真实模型完成：电商 35 题 weak/strong 均 35/35，contract 早停 35/35 且成本 25,040 vs adaptive 99,497。
- A31 Trace 成本敏感 router 完成：BIRD 199 题 GroupCV，103/199、成本 6,991（weak 95/883；always-strong 118/8,991；oracle 125/3,083）。
- 全仓 **206 tests passed**（worktree `feat/b-trace-policy`，含 remote A30–A32/C33）。
- 待扩展：BIRD 200+ 题、按需 probe、learned semantic verifier；真实模型 E2 的 A/B/C 实验结果已归档。
- E1/E2 原始结果：`docs/evaluation/runs/gold_e1/`、`docs/evaluation/runs/mock_e2/`。

## 快速验证

```bash
python -m pytest -q
python -m backend.tests.eval.runner --candidate-source gold --groups A,B,C
python -m backend.tests.eval.runner --candidate-source llm --llm mock \
    --faults BM-06,BM-16 --security-mode both
```