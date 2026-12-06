# P0/P1：错误感知的自适应测试时计算（Text-to-SQL）

- 状态：**代码、BIRD 加载器、Schema linking、mock 实验完成；真实弱/强模型实验待 API Key。**
- 入口：`python -m backend.tests.eval.adaptive_runner`
- 原始结果：`docs/evaluation/runs/adaptive_pilot/{invalid,semantic}/`
- 相关论文：FrugalGPT（2305.05176）、LEVER（2302.08468）、Self-Consistency（2203.11171）、CHESS（2405.16755）、CHASE-SQL（2410.01943）、MCS-SQL（2405.07467）、Snell et al.（2408.03314）、RouteLLM（2406.18665）

## 1. 方法：用 SQL 原生信号分配计算

控制器**不看 gold**，只用 Validator/Executor 的反馈和题目特征：

| 信号 | 动作 | 依据 |
|---|---|---|
| `SECURITY_VIOLATION` / `QUERY_TIMEOUT` | **STOP**，不再调用模型 | 安全红线；错误不可修复 |
| `SQL_SYNTAX_ERROR` / `UNKNOWN_TABLE` / `UNKNOWN_COLUMN` / `DIALECT_INCOMPATIBLE` | **REPAIR**（弱模型 1 次） | 局部错误，Self-Debug 式串行修订更便宜 |
| 可执行但问题复杂（聚合/多表/时间/Top-K 关键词） | **RESAMPLE K=3**，执行结果全一致才接受 | Snell：难题适合并行采样；Self-Consistency 一致门控 |
| 采样结果不一致或修复后仍失败 | **ESCALATE** 到强模型 | FrugalGPT/RouteLLM 级联 |
| 简单题且可执行 | **ACCEPT**，不再花调用 | 成本控制 |

与现有 C 组的区别：C 是“固定 ≤2 次修复”；这里是按错误类型选择修复 / 重采样 / 升级，并且安全错误不进入任何额外调用。

## 2. 受控结果（35 题，n/CI，Mock 弱/强模型 + 真实 Validator/Executor）

> 弱/强模型行为与 10× 价格比是确定性仿真；真实模型结果必须用 API 重跑。成本单位 = weak tokens ×1 + strong tokens ×10。

### invalid profile：弱模型 hard case 输出非法 SQL（6 题）

| 策略 | 正确率 | 95% CI | 弱调用 | 强调用 | 修复 | 重采样 | 成本单位 | 相对 always-strong |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| weak | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 0 | 0 | 9,759 | −90.1% |
| strong | 35/35 = 100% | [90.11, 100] | 0 | 35 | 0 | 0 | 99,020 | 0% |
| fixed_repair | 35/35 = 100% | [90.11, 100] | 41 | 0 | 6 | 0 | 11,555 | −88.3% |
| fixed_cascade | 35/35 = 100% | [90.11, 100] | 35 | 6 | 0 | 0 | 27,059 | −72.7% |
| agreement K=3 | 35/35 = 100% | [90.11, 100] | 105 | 6 | 0 | 70 | 46,577 | −53.0% |
| **adaptive** | **35/35 = 100%** | [90.11, 100] | 59 | **0** | 6 | 18 | **16,673** | **−83.2%** |

### semantic profile：弱模型 hard case 输出“可执行但漏过滤”的 SQL（6 题）

| 策略 | 正确率 | 95% CI | 弱调用 | 强调用 | 修复 | 重采样 | 成本单位 | 相对 always-strong |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| weak | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 0 | 0 | 9,878 | −90.0% |
| strong | 35/35 = 100% | [90.11, 100] | 0 | 35 | 0 | 0 | 99,020 | 0% |
| fixed_repair | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 0 | 0 | 9,878 | 便宜但错 6 题 |
| fixed_cascade | 29/35 = 82.86% | [67.32, 91.90] | 35 | 0 | 0 | 0 | 9,878 | 便宜但错 6 题 |
| agreement K=3 | 35/35 = 100% | [90.11, 100] | 105 | 6 | 0 | 70 | 46,984 | −52.5% |
| **adaptive** | **35/35 = 100%** | [90.11, 100] | 65 | 6 | 0 | 30 | **35,758** | **−63.9%** |

### 解读

1. **invalid**：修复比升级强模型便宜；adaptive 完全不调用强模型，成本比 fixed_cascade 低约 38%。fixed_repair 更便宜（11,555），但它无法处理语义错。
2. **semantic**：硬校验/修复都发现不了“可执行但错”；自适应在复杂题上重采样，结果不一致才升级，恢复到 100%，且比 agreement（对全量题重采样）便宜约 24%。
3. **一个策略覆盖两种失败模式**：adaptive 在 invalid 上 100% / 0 强调用，在 semantic 上 100% / 6 强调用；fixed_repair 和 fixed_cascade 各只在一种模式上有效。
4. 这是**成本-正确率**权衡，不是纯延迟加速；重采样会增加延迟（模型网络），报告必须同时给 P50/P95。

## 3. P1 Schema linking

实现：`backend/tests/eval/schema_linking.py`。

- 词法/表级选择：问题 token 与表名、列名、描述的 overlap；保留 top-k（默认 5）+ 外键闭包；无匹配时回退全 Schema（中文问题对英文标识符的安全回退）。
- 只影响**生成 Prompt**；`SQLValidator`/`SQLiteAdapter` 仍使用完整 policy 白名单，安全边界不收窄。
- 度量：`prompt_tokens_full` vs `prompt_tokens_used` 已写入每次运行的 `summary.json` / `per_case.csv`。
- 测试：`test_efficient_data.py` 验证相关表选择、FK 闭包、无匹配回退。

> 当前 6 表、中文问题/英文 schema 的电商库基本会回退全 Schema；Schema linking 的收益要在 BIRD/大 schema 上测，不能拿 6 表结果说事。

## 4. BIRD 加载器

`backend/tests/eval/cases.py`：

- 支持 BIRD dev 目录：`dev.json` / `dev_20240627/dev.json` + `dev_databases/<db_id>/<db_id>.sqlite`。
- 从 SQLite 自动派生 `SchemaPolicy`（所有用户表/列），把 `evidence` 拼入问题 Prompt。
- `--difficulty simple,moderate,challenging` 分层；`--limit` 按难度轮转取子集。
- 运行：

```bash
python -m backend.tests.eval.adaptive_runner --dataset bird --bird-dir /path/to/bird/dev_20240627 \
    --limit 100 --difficulty simple,moderate,challenging --llm mock
```

Mock 在 BIRD 上只是加载器/管线冒烟（弱/强都返回 gold）；真实结果必须用 `--llm real`。

## 5. 真实 API 运行（待 Key）

```bash
export OPENAI_API_KEY=...
export OPENAI_BASE_URL=https://api.openai.com/v1   # 或兼容端点

# E-commerce 35 题：真实弱/强模型 + 自适应
python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm real \
    --weak-model <small-model> --strong-model <large-model> \
    --k 3 --strong-ratio 10 --out docs/evaluation/runs/adaptive_real_ecommerce

# BIRD dev 100 题 + schema linking
python -m backend.tests.eval.adaptive_runner --dataset bird \
    --bird-dir /path/to/bird/dev_20240627 --limit 100 --llm real \
    --weak-model <small-model> --strong-model <large-model> \
    --schema-linking --k 3 --out docs/evaluation/runs/adaptive_real_bird
```

需要**两个模型**；如果只有一个，可以只跑真实 E2（`runner.py`），无法做弱→强对比。成本按实际 `usage` 统计；`--strong-ratio` 仅用于模拟/汇总成本单位，真实美元成本用模型价格表另算。

### 5.1 接线验证（无需 Key）

`backend/tests/eval/fake_openai_server.py` 提供本地 OpenAI 兼容 `/v1/chat/completions`，用同一套弱/强行为回放；`test_fake_openai_server.py` 走真实 `OpenAILLMAdapter`（OpenAI SDK → HTTP），验证模型名、usage、响应解析和 runner 接线。真实 API 到后只需替换 `OPENAI_BASE_URL` / 模型名。

```bash
python -m backend.tests.eval.fake_openai_server --port 8765 &
OPENAI_API_KEY=test OPENAI_BASE_URL=http://127.0.0.1:8765/v1 \
python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm real \
    --weak-model fake-weak --strong-model fake-strong --out docs/evaluation/runs/adaptive_sdk_smoke
```

## 6. 局限与下一步

- 弱/强模型行为、hard case、10× 价格比都是仿真；**不能把这些数字写成真实模型结论**。
- 35 题/6 表只能 smoke；论文级需要 BIRD dev（至少 100–200 题）或 Spider 2.0-lite。BIRD 判定沿用同一位置式结果比较，列顺序/LIMIT 次序口径需在正式报告中说明。
- 控制器目前是规则 + 题目关键词，不是学习型 router；真实部署需在 dev 集上学阈值，避免 oracle hard set。
- Schema linking 是词法表级原型；需要 embedding/LLM 选择和列级裁剪才能接近 CHESS/RSL-SQL。当前只在合成 schema 上验证选择/FK 闭包/回退，**尚未在 BIRD 上测 token 节省与准确率变化**。
- CHASE-SQL/MCS-SQL 的成对/多选选择器尚未实现；当前用执行结果一致性代替。
- `semantic` 失败模式只覆盖“漏过滤”这一种；真实模型的语义错误更多样。

**结论**：P0/P1 的机制已实现并可被 API 一键替换为真实模型；当前证据支持“错误类型感知的计算分配优于固定修复/固定级联”，但仍不足以作为论文级真实模型结论。