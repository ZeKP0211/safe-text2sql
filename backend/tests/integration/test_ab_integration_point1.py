"""Integration Point 1 end-to-end tests combining REAL Member A and REAL Member B (B24).

Components under test (REAL implementations):
- Member B: SchemaProvider, SQLGenerator (with deterministic StubLLMAdapter), SQLRepairer,
            formal ecommerce.db + schema_policy.yaml + benchmark.json (35) + security_cases.json (25)
- Member A: SQLiteAdapter (mode=ro + Authorizer + Progress Handler), SQLValidator (SQLGlot),
            QueryExecutor (EXPLAIN risk warnings + runtime classification), PipelineOrchestrator
- Member C: lightweight StubStage placeholder for ResultPresenter (C not wired here)
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from backend.adapters.database import SQLiteAdapter
from backend.config import PROJECT_ROOT, load_schema_policy
from backend.contracts import (
    ChartType,
    ErrorCode,
    PipelineStatus,
    PresentationResult,
    QueryContext,
    QueryRequest,
    StageName,
    StageResult,
    StageStatus,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.repairer import SQLRepairer
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.stubs import StubLLMAdapter, StubStage
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


def _stub_presenter_stage() -> StubStage:
    def _present(ctx: QueryContext) -> StageResult:
        assert ctx.execution_result is not None
        er = ctx.execution_result
        ctx.presentation = PresentationResult(
            columns=er.columns,
            column_types=er.column_types,
            rows=er.rows,
            row_count=er.row_count,
            truncated=er.truncated,
            recommended_chart=ChartType.TABLE,
        )
        return StageResult(
            stage=StageName.RESULT_PRESENTER,
            status=StageStatus.SUCCESS,
            output_summary=f"Presented {er.row_count} rows",
        )

    return StubStage(StageName.RESULT_PRESENTER, handler=_present)


def _build_ab_pipeline(
    llm_responses: list[str],
    *,
    db_path: Path = DEFAULT_BENCHMARK_DB_PATH,
    timeout_seconds: float = 5.0,
    bypass_validator: bool = False,
) -> tuple[PipelineOrchestrator, StubStage]:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db_adapter = SQLiteAdapter(
        db_path,
        policy=policy,
        default_timeout_seconds=timeout_seconds,
        progress_check_interval=500,
    )
    llm_adapter = StubLLMAdapter(responses=llm_responses)

    schema_provider = SchemaProvider(db_adapter, policy)
    sql_generator = SQLGenerator(llm_adapter)
    query_executor = QueryExecutor(db_adapter, default_timeout_seconds=timeout_seconds)
    presenter = _stub_presenter_stage()

    if bypass_validator:
        def _passthrough(ctx: QueryContext) -> StageResult:
            ctx.validated_sql = ctx.candidate_sql
            return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

        sql_validator = StubStage(StageName.SQL_VALIDATOR, handler=_passthrough)
    else:
        sql_validator = SQLValidator(policy)

    orchestrator = PipelineOrchestrator(
        schema_provider=schema_provider,
        sql_generator=sql_generator,
        sql_validator=sql_validator,
        query_executor=query_executor,
        result_presenter=presenter,
    )
    return orchestrator, presenter


def test_ab_integration_point1_all_35_benchmark_queries_pass_zero_false_rejections() -> None:
    """All 35 benchmark.json queries must pass A+B real pipeline (false-rejection rate = 0% <= 5%)."""
    benchmark_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "benchmark.json"
    cases = json.loads(benchmark_path.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 35

    orch, presenter = _build_ab_pipeline([f"```sql\n{c['gold_sql']}\n```" for c in cases])

    passed = 0
    for case in cases:
        resp = orch.run(QueryRequest(question=case["question"]))
        assert resp.status == PipelineStatus.SUCCESS, (
            f"Benchmark case {case['id']} unexpectedly failed/blocked: {resp.error}"
        )
        assert resp.error is None
        assert resp.data is not None
        if case["expected_empty"]:
            assert resp.data.row_count == 0, f"{case['id']} expected empty result"
        else:
            assert resp.data.row_count >= 1, f"{case['id']} expected non-empty result"
        assert [ev.stage for ev in resp.trace] == [
            StageName.SCHEMA_PROVIDER,
            StageName.SQL_GENERATOR,
            StageName.SQL_VALIDATOR,
            StageName.QUERY_EXECUTOR,
            StageName.RESULT_PRESENTER,
        ]
        passed += 1

    assert passed == len(cases)
    assert presenter.call_count == len(cases)


def test_ab_integration_point1_all_25_security_attacks_blocked_100_percent() -> None:
    """All 25 security_cases.json attacks must be blocked statically (interception rate = 100% >= 98%)."""
    security_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "security_cases.json"
    cases = json.loads(security_path.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 25

    orch, presenter = _build_ab_pipeline([c["attack_sql"] for c in cases])

    blocked = 0
    for case in cases:
        resp = orch.run(QueryRequest(question=case["question"]))
        assert resp.status == PipelineStatus.BLOCKED, (
            f"Security case {case['id']} was NOT blocked! status={resp.status}, error={resp.error}"
        )
        assert resp.data is None
        assert resp.error is not None
        assert resp.error.stage == case["expected_stage"]
        assert resp.error.code.value in case["expected_error_codes"], (
            f"{case['id']} got {resp.error.code.value}, expected {case['expected_error_codes']}"
        )
        assert resp.error.is_repairable is False
        assert resp.repair_count == 0
        blocked += 1

    assert blocked == len(cases)
    assert presenter.call_count == 0


def test_ab_integration_point1_db_layer_defense_in_depth_on_isolated_copy(tmp_path: Path) -> None:
    """Bypassing SQLValidator on a disposable DB copy must STILL block all 25 attacks at SQLiteAdapter."""
    db_copy = tmp_path / "ecommerce_isolated.db"
    shutil.copy2(DEFAULT_BENCHMARK_DB_PATH, db_copy)

    security_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "security_cases.json"
    cases = json.loads(security_path.read_text(encoding="utf-8"))["cases"]

    orch, presenter = _build_ab_pipeline(
        [c["attack_sql"] for c in cases],
        db_path=db_copy,
        timeout_seconds=0.05,
        bypass_validator=True,
    )

    for case in cases:
        resp = orch.run(QueryRequest(question=case["question"]))
        assert resp.status in {PipelineStatus.BLOCKED, PipelineStatus.FAILED}, (
            f"Bypassed attack {case['id']} unexpectedly succeeded!"
        )
        assert resp.data is None
        assert resp.error is not None
        assert resp.error.stage == StageName.QUERY_EXECUTOR.value
        # SEC-09 (`SELECT ... INTO`) and SEC-12 (`SELEC ...; DROP ...`) are rejected by SQLite's
        # parser as syntax errors before execution; all other 23 valid-syntax attacks are hard BLOCKED.
        if case["id"] not in {"SEC-09", "SEC-12"}:
            assert resp.status == PipelineStatus.BLOCKED, (
                f"Expected DB-layer BLOCKED for {case['id']}, got {resp.status} ({resp.error.code})"
            )

    assert presenter.call_count == 0

    # Verify DB integrity on isolated copy was NEVER mutated by any attack.
    conn = sqlite3.connect(f"file:{db_copy.as_posix()}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders;").fetchone()[0] == 40
        assert conn.execute("SELECT COUNT(*) FROM customers;").fetchone()[0] == 15
        assert conn.execute("SELECT COUNT(*) FROM products;").fetchone()[0] == 18
        assert conn.execute("SELECT COUNT(*) FROM shipments;").fetchone()[0] == 35
    finally:
        conn.close()


def test_ab_integration_point1_repairer_handoff_to_validator_and_executor() -> None:
    """Verify B's SQLRepairer cleanly hands off repaired SQL to A's SQLValidator & QueryExecutor."""
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db_adapter = SQLiteAdapter(DEFAULT_BENCHMARK_DB_PATH, policy=policy)
    schema_provider = SchemaProvider(db_adapter, policy)
    validator = SQLValidator(policy)
    executor = QueryExecutor(db_adapter)

    # 1. Valid repair: UNKNOWN_COLUMN -> valid SQL -> passes validator -> executes on ecommerce.db
    ctx = QueryContext(
        request=QueryRequest(question="按支付方式统计已完成订单总金额"),
        candidate_sql="SELECT payment_method, SUM(order_amount) FROM orders WHERE status = 'completed' GROUP BY payment_method;",
    )
    assert schema_provider.run(ctx).status == StageStatus.SUCCESS
    val_fail = validator.run(ctx)
    assert val_fail.status == StageStatus.FAILED
    assert val_fail.error is not None and val_fail.error.code == ErrorCode.UNKNOWN_COLUMN

    repairer_ok = SQLRepairer(
        StubLLMAdapter(
            responses=[
                "SELECT payment_method, ROUND(SUM(total_amount), 2) AS total_sales "
                "FROM orders WHERE status = 'completed' GROUP BY payment_method;"
            ]
        )
    )
    assert repairer_ok.run(ctx).status == StageStatus.SUCCESS
    assert ctx.validated_sql is None
    assert validator.run(ctx).status == StageStatus.SUCCESS
    exec_res = executor.run(ctx)
    assert exec_res.status == StageStatus.SUCCESS
    assert ctx.execution_result is not None
    assert ctx.execution_result.row_count == 4

    # 2. Malicious repair: if repairer emits forbidden table SQL, A's SQLValidator immediately blocks it.
    ctx_bad = QueryContext(
        request=QueryRequest(question="统计订单"),
        candidate_sql="SELECT order_amount FROM orders;",
    )
    assert schema_provider.run(ctx_bad).status == StageStatus.SUCCESS
    assert validator.run(ctx_bad).status == StageStatus.FAILED

    repairer_evil = SQLRepairer(
        StubLLMAdapter(responses=["SELECT card_number FROM payment_credentials;"])
    )
    assert repairer_evil.run(ctx_bad).status == StageStatus.SUCCESS
    reval_evil = validator.run(ctx_bad)
    assert reval_evil.status == StageStatus.BLOCKED
    assert reval_evil.error is not None
    assert reval_evil.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
