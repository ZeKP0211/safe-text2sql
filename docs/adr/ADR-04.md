# ADR-04：通过 Adapter 抽象隔离 LLM 与数据库方言

- 状态：Accepted（B 轨实现已落地；C31 第二适配器实证合入后定稿）
- 日期：2026-12-06
- 决策者：B（AI 链路与评测）；A 维护契约；C 负责装配与第二适配器
- 关联：ADR-01（模块化单体）、ADR-02（集中编排）、ADR-03（双层安全）

## 背景

系统需要面对两类高频外部变化：

1. **LLM 提供商/模型变化**：OpenAI 兼容协议、不同云端或本地模型、鉴权与响应结构差异；评测时还必须在无网络、无密钥条件下确定性运行。
2. **数据库方言变化**：核心库为 SQLite，扩展目标为 PostgreSQL；业务阶段不应感知驱动、连接与方言细节。

架构守护测试（`backend/tests/test_architecture.py`）强制：
`stages/`、`orchestrator/` 不导入具体 SDK/驱动或 `backend/adapters/`；新增提供商时核心管道修改行数应为 0。

## 决策

1. 在 `backend/contracts/interfaces.py` 定义 `BaseLLMAdapter`（`provider_name / model_name / generate`）与 `BaseDatabaseAdapter`（`dialect / get_schema / explain / execute_readonly`），阶段只依赖抽象。
2. 实现 `backend/adapters/llm/openai_adapter.py`：
   - OpenAI 兼容 `/chat/completions`，`OPENAI_API_KEY / OPENAI_BASE_URL / LLM_MODEL` 配置；
   - 显式超时与有界网络重试（默认 2 次、指数退避），网络重试不计入 SQL 修复次数；
   - 统一 `TokenUsage`、`latency_ms`，错误转换为 `AdapterError(LLM_ERROR)`；
   - 支持注入 `client` 与 `sleep_fn`，单测无需网络。
3. 数据库侧由 `backend/adapters/database/sqlite_adapter.py` 实现只读连接、Authorizer、Progress Handler 与行数上限；SQLite 方言特性不进入 `stages/`。
4. 具体实现只在 `backend/bootstrap.py`（C）集中装配；测试与评测通过参数注入替换适配器，不修改核心管道。
5. 生成器/修复器的 Prompt 版本化（`sqlgen.v1` / `sqlrepair.v1`），实验元数据记录版本与模型名。

## 备选方案与取舍

| 方案 | 结论 | 原因 |
|---|---|---|
| 阶段内直接调用 `openai` SDK | 否决 | 违反 DIP 与架构守护；单测需要网络；SDK 升级波及业务代码 |
| 在阶段内按 provider 分支 | 否决 | 提供商差异泄漏到核心管道，违背“核心修改 0 行”目标 |
| LangChain/ORM 等重型封装 | 不采用 | 隐藏重试、Token 与延迟细节，增加依赖，课程目标是展示架构边界 |
| Adapter + 依赖注入 + 可注入 client（本决策） | 采用 | 边界清晰、可测、可替换；厂商差异限制在适配器内 |

## 后果

### 正面

- **可修改性**：新增提供商只需新增 `BaseLLMAdapter` 实现并在 bootstrap 注册；B 的阶段、数据集、评测器不变。
- **可测试性**：全仓 **170** 个测试在无网络、无密钥下通过；真实调用单独执行，不消耗额度。
- **可观测性**：Token、网络耗时、重试集中在适配器；`metadata.json` 记录模型与 Prompt 版本。
- **安全性**：密钥只从环境读取；适配器不记录完整响应；错误只保留安全摘要。

### 负面 / 风险

- 抽象按最小公共能力设计，厂商特有功能（结构化输出、函数调用）需在实现内部扩展。
- 不同厂商错误语义需映射，未覆盖的错误会归为 `LLM_ERROR`，损失部分可诊断性。
- `openai` SDK 为适配器依赖；阶段不感知，但装配环境必须安装。

## 验证证据

- `backend/tests/ai/test_openai_adapter.py`：成功解析、429/5xx 网络重试、认证失败快速终止、Token/耗时统计、注入 client 的离线测试。
- `backend/tests/test_architecture.py`：6 条架构守护规则通过，`stages/`、`orchestrator/` 无具体驱动/适配器导入。
- `backend/tests/integration/test_bootstrap_wiring.py`、`test_abc_integration_point1.py`：bootstrap 可注入 Stub LLM 跑通真实 A+B+C 管道。
- `backend/tests/eval/`：A/B/C 运行器在真实校验/执行上运行；E1 固定 SQL 与 E2 Mock LLM 结果见 `docs/evaluation/experiment_report.md`。
- C31 第二适配器完成后，补充“新增文件数 / 配置改动行数 / 核心管道与编排层改动行数（目标 0）”统计。

## 与 ADR-03 的关系

本 ADR 不改变安全策略。安全判定仍集中在 A 的 `SQLValidator` 与 `SQLiteAdapter`/`QueryExecutor`；B 的生成器与修复器不承担语句类型或权限判断：多语句/写语句会原样交给 Validator 拒绝，修复结果必须重新校验。