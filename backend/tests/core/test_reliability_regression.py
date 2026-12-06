"""Reliability, concurrency isolation, and Integration Point 2 end-to-end regression tests (A32).

Verifies:
1. Concurrent requests executing simultaneously through a single shared PipelineOrchestrator
   keep 100% isolated QueryContext, TraceRecorder, TraceEvents, repair_history, and results.
2. Full Integration Point 2 end-to-end scenarios combining REAL A + REAL B + REAL C:
   - Success on first attempt
   - Single-round repair success (real SQLRepairer -> real SQLValidator -> real QueryExecutor -> real ResultPresenter)
   - Two-round repair failure (MAX_REPAIR_EXCEEDED)
   - Malicious SQL emitted by SQLRepairer blocked by SQLValidator
   - Runtime timeout blocked without entering SQLRepairer
   - Empty result & LLM error graceful handling
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from backend.adapters.database import SQLiteAdapter
from backend.config import load_schema_policy
from backend.contracts import (
    AdapterError,
    BaseLLMAdapter,
    ChartType,
    ErrorCode,
    LLMResponse,
    PipelineStatus,
    QueryContext,
    QueryRequest,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
    TokenUsage,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.repairer import SQLRepairer
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.stubs import StubLLMAdapter, StubStage
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


class _StatelessScenarioLLMAdapter(BaseLLMAdapter):
    """Thread-safe stateless LLM stub routing responses solely from prompt content."""

    @property
    def provider_name(self) -> str:
        return "concurrent-stub"

    @property
    def model_name(self) -> str:
        return "concurrent-stub-v1"

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        if "CONC_LLM_FAIL" in user_prompt:
            raise AdapterError(
                StructuredError(
                    code=ErrorCode.LLM_ERROR,
                    message="模拟上游模型不可用",
                    stage=StageName.SQL_GENERATOR.value,
                )
            )

        is_repair = "Error Code:" in user_prompt

        if "CONC_SECURITY" in user_prompt:
            sql = "SELECT card_number FROM payment_credentials;"
        elif "CONC_REPAIR_1" in user_prompt:
            if not is_repair:
                sql = "SELECT payment_method, SUM(bad_amount) FROM orders GROUP BY payment_method;"
            else:
                sql = (
                    "SELECT payment_method, ROUND(SUM(total_amount), 2) AS total_sales "
                    "FROM orders WHERE status = 'completed' GROUP BY payment_method "
                    "ORDER BY total_sales DESC;"
                )
        elif "CONC_REPAIR_2" in user_prompt:
            if not is_repair:
                sql = "SELECT bad_col_a FROM orders;"
            elif "UNKNOWN_COLUMN" in user_prompt:
                sql = (
                    "SELECT DATE_TRUNC('month', order_date) AS m, SUM(total_amount) "
                    "FROM orders WHERE status = 'completed' GROUP BY m;"
                )
            else:
                sql = (
                    "SELECT strftime('%Y-%m', order_date) AS order_month, "
                    "ROUND(SUM(total_amount), 2) AS monthly_sales "
                    "FROM orders WHERE status = 'completed' AND order_date >= '2025-01-01' "
                    "GROUP BY order_month ORDER BY order_month ASC;"
                )
        elif "CONC_MAX_FAIL" in user_prompt:
            sql = "SELECT always_missing_column FROM orders;"
        elif "CONC_EMPTY" in user_prompt:
            sql = "SELECT order_no FROM orders WHERE order_date >= '2035-01-01';"
        else:
            sql = "SELECT id, name FROM categories ORDER BY id ASC;"

        return LLMResponse(
            content=sql,
            model=self.model_name,
            provider=self.provider_name,
            latency_ms=2.0,
            usage=TokenUsage(prompt_tokens=40, completion_tokens=15, total_tokens=55),
        )


def _build_m2_pipeline(
    llm_adapter: BaseLLMAdapter,
    *,
    timeout_seconds: float = 5.0,
    max_repair_attempts: int = 2,
    bypass_validator: bool = False,
) -> PipelineOrchestrator:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db_adapter = SQLiteAdapter(
        DEFAULT_BENCHMARK_DB_PATH,
        policy=policy,
        default_timeout_seconds=timeout_seconds,
        progress_check_interval=500,
    )
    if bypass_validator:
        def _passthrough(ctx: QueryContext) -> StageResult:
            ctx.validated_sql = ctx.candidate_sql
            return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

        validator = StubStage(StageName.SQL_VALIDATOR, handler=_passthrough)
    else:
        validator = SQLValidator(policy)

    return PipelineOrchestrator(
        schema_provider=SchemaProvider(db_adapter, policy),
        sql_generator=SQLGenerator(llm_adapter),
        sql_validator=validator,
        query_executor=QueryExecutor(db_adapter, default_timeout_seconds=timeout_seconds),
        result_presenter=ResultPresenter(),
        sql_repairer=SQLRepairer(llm_adapter),
        max_repair_attempts=max_repair_attempts,
    )


def test_concurrent_requests_maintain_strict_trace_and_context_isolation() -> None:
    """A32 reliability: 24 concurrent mixed requests share one orchestrator with zero cross-talk."""
    orchestrator = _build_m2_pipeline(_StatelessScenarioLLMAdapter())

    workload = [
        ("CONC_OK", PipelineStatus.SUCCESS, 0, None),
        ("CONC_REPAIR_1", PipelineStatus.SUCCESS, 1, None),
        ("CONC_REPAIR_2", PipelineStatus.SUCCESS, 2, None),
        ("CONC_SECURITY", PipelineStatus.BLOCKED, 0, ErrorCode.FORBIDDEN_TABLE_ACCESS),
        ("CONC_MAX_FAIL", PipelineStatus.FAILED, 2, ErrorCode.MAX_REPAIR_EXCEEDED),
        ("CONC_EMPTY", PipelineStatus.SUCCESS, 0, None),
        ("CONC_LLM_FAIL", PipelineStatus.FAILED, 0, ErrorCode.LLM_ERROR),
    ] * 4  # 28 concurrent requests

    def _run_one(item):
        tag, expected_status, expected_repairs, expected_err = item
        resp = orchestrator.run(QueryRequest(question=f"[{tag}] 并发隔离验证"))
        return tag, expected_status, expected_repairs, expected_err, resp

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_run_one, workload))

    trace_ids = [r[4].trace_id for r in results]
    assert len(set(trace_ids)) == len(results), "Every concurrent request must have a unique trace_id"

    for tag, expected_status, expected_repairs, expected_err, resp in results:
        assert resp.status == expected_status, f"{tag} got {resp.status} ({resp.error})"
        assert resp.repair_count == expected_repairs, f"{tag} repair_count={resp.repair_count}"
        assert len(resp.repair_history) == expected_repairs
        assert [ev.step_index for ev in resp.trace] == list(range(1, len(resp.trace) + 1))
        assert all(ev.trace_id == resp.trace_id for ev in resp.trace)

        if expected_err is not None:
            assert resp.error is not None and resp.error.code == expected_err
            assert resp.data is None
        else:
            assert resp.error is None
            assert resp.data is not None

        for idx, ev in enumerate(resp.trace):
            if ev.stage == StageName.SQL_REPAIRER and ev.status == StageStatus.SUCCESS:
                assert resp.trace[idx + 1].stage == StageName.SQL_VALIDATOR


def test_integration_point2_end_to_end_real_abc_scenarios() -> None:
    """Integration Point 2 E2E: real A + real B (incl. SQLRepairer) + real C (ResultPresenter)."""
    # 1. One-round real repair success -> bar chart from real ResultPresenter
    orch_ok = _build_m2_pipeline(
        StubLLMAdapter(
            responses=[
                "SELECT payment_method, SUM(bad_amount) FROM orders GROUP BY payment_method;",
                (
                    "```sql\n"
                    "SELECT payment_method, ROUND(SUM(total_amount), 2) AS total_sales "
                    "FROM orders WHERE status = 'completed' "
                    "GROUP BY payment_method ORDER BY total_sales DESC;\n"
                    "```"
                ),
            ]
        )
    )
    r_repaired = orch_ok.run(QueryRequest(question="按支付方式统计已完成订单总金额"))
    assert r_repaired.status == PipelineStatus.SUCCESS
    assert r_repaired.repair_count == 1
    assert r_repaired.data is not None
    assert r_repaired.data.row_count == 4
    assert r_repaired.data.recommended_chart == ChartType.BAR
    assert r_repaired.data.chart_config is not None
    assert r_repaired.data.chart_config.echarts_option is not None
    assert r_repaired.token_usage.total_tokens > 0

    # 2. Repair produces malicious SQL -> real SQLValidator blocks it immediately
    orch_evil = _build_m2_pipeline(
        StubLLMAdapter(
            responses=[
                "SELECT bad_col FROM customers;",
                "SELECT card_number, billing_secret FROM payment_credentials;",
            ]
        )
    )
    r_evil = orch_evil.run(QueryRequest(question="查客户消费"))
    assert r_evil.status == PipelineStatus.BLOCKED
    assert r_evil.repair_count == 1
    assert r_evil.data is None
    assert r_evil.error is not None
    assert r_evil.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert r_evil.error.stage == StageName.SQL_VALIDATOR.value

    # 3. Two repairs still fail -> MAX_REPAIR_EXCEEDED
    orch_fail = _build_m2_pipeline(
        StubLLMAdapter(
            responses=[
                "SELECT bad_0 FROM orders;",
                "SELECT bad_1 FROM orders;",
                "SELECT bad_2 FROM orders;",
            ]
        )
    )
    r_fail = orch_fail.run(QueryRequest(question="两轮修复失败"))
    assert r_fail.status == PipelineStatus.FAILED
    assert r_fail.repair_count == 2
    assert r_fail.error is not None and r_fail.error.code == ErrorCode.MAX_REPAIR_EXCEEDED

    # 4. Runtime timeout -> BLOCKED without calling SQLRepairer
    infinite_cte = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) "
        "SELECT COUNT(*) FROM cnt;"
    )
    orch_to = _build_m2_pipeline(
        StubLLMAdapter(responses=[infinite_cte, "SELECT 1;"]),
        timeout_seconds=0.05,
        bypass_validator=True,
    )
    r_to = orch_to.run(QueryRequest(question="超时不可修复验证"))
    assert r_to.status == PipelineStatus.BLOCKED
    assert r_to.repair_count == 0
    assert r_to.error is not None and r_to.error.code == ErrorCode.QUERY_TIMEOUT
    assert all(ev.stage != StageName.SQL_REPAIRER for ev in r_to.trace)
