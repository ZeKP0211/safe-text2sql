"""Integration Point 2 A+B end-to-end acceptance tests (A30-A32 + B30-B34).

Verifies A (PipelineOrchestrator bounded repair state machine, TraceRecorder, SQLValidator,
QueryExecutor, SQLiteAdapter) integrated directly with B (SchemaProvider, SQLGenerator,
SQLRepairer with redaction & UNREPAIRABLE handling, EvalRunner A/B/C ablation, semantic
judge, benchmark.json, security_cases.json) on the formal `ecommerce.db` — independent of C.
"""

from __future__ import annotations

import json
from pathlib import Path

from backend.adapters.database import SQLiteAdapter
from backend.config import PROJECT_ROOT, load_schema_policy
from backend.contracts import (
    ChartType,
    ErrorCategory,
    ErrorCode,
    ExecutionResult,
    PipelineStatus,
    PresentationResult,
    QueryContext,
    QueryRequest,
    StageName,
    StageResult,
    StageStatus,
)
from backend.observability import TraceRecorder
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.repairer import SQLRepairer
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.stubs import StubLLMAdapter, StubStage
from backend.tests.eval.judge import compare_results
from backend.tests.eval.runner import EvalRunner, RunConfig
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


def _stub_presenter() -> StubStage:
    def _present(ctx: QueryContext) -> StageResult:
        assert ctx.execution_result is not None
        er = ctx.execution_result
        ctx.presentation = PresentationResult(
            columns=list(er.columns),
            column_types=dict(er.column_types),
            rows=list(er.rows),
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


def _build_ab_m2_pipeline(
    responses: list[str],
    *,
    timeout_s: float = 5.0,
    max_repair_attempts: int = 2,
    bypass_validator: bool = False,
) -> tuple[PipelineOrchestrator, StubLLMAdapter, StubStage]:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db = SQLiteAdapter(
        DEFAULT_BENCHMARK_DB_PATH,
        policy=policy,
        default_timeout_seconds=timeout_s,
        progress_check_interval=500,
    )
    llm = StubLLMAdapter(responses=responses)
    redact_terms = list(policy.forbidden_tables) + [
        col for cols in policy.forbidden_columns.values() for col in cols
    ]
    presenter = _stub_presenter()

    if bypass_validator:
        def _passthrough(ctx: QueryContext) -> StageResult:
            ctx.validated_sql = ctx.candidate_sql
            return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

        validator: StubStage | SQLValidator = StubStage(
            StageName.SQL_VALIDATOR, handler=_passthrough
        )
    else:
        validator = SQLValidator(policy)

    orchestrator = PipelineOrchestrator(
        schema_provider=SchemaProvider(db, policy),
        sql_generator=SQLGenerator(llm),
        sql_validator=validator,
        query_executor=QueryExecutor(db, default_timeout_seconds=timeout_s),
        result_presenter=presenter,
        sql_repairer=SQLRepairer(llm, redact_terms=redact_terms),
        trace_recorder_factory=TraceRecorder,
        max_repair_attempts=max_repair_attempts,
    )
    return orchestrator, llm, presenter


def _assert_m2_invariants(resp) -> None:
    assert [ev.step_index for ev in resp.trace] == list(range(1, len(resp.trace) + 1))
    assert all(ev.trace_id == resp.trace_id for ev in resp.trace)
    assert resp.repair_count == len(resp.repair_history)
    assert resp.repair_count <= 2
    assert [r.attempt for r in resp.repair_history] == list(range(1, resp.repair_count + 1))
    for idx, ev in enumerate(resp.trace):
        if ev.stage == StageName.SQL_REPAIRER and ev.status == StageStatus.SUCCESS:
            assert idx + 1 < len(resp.trace)
            assert resp.trace[idx + 1].stage == StageName.SQL_VALIDATOR


def test_ab_m2_two_round_repair_matches_gold_semantically() -> None:
    """Two-round repair: Validator UNKNOWN_COLUMN -> Repair 1 -> Executor DIALECT_INCOMPATIBLE -> Repair 2 -> Gold match."""
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db = SQLiteAdapter(DEFAULT_BENCHMARK_DB_PATH, policy=policy)
    benchmark = json.loads(
        (Path(PROJECT_ROOT) / "backend/tests/eval/benchmark.json").read_text(encoding="utf-8")
    )["cases"]
    bm26 = next(c for c in benchmark if c["id"] == "BM-26")
    expected = db.execute_readonly(bm26["gold_sql"])

    orch, llm, presenter = _build_ab_m2_pipeline(
        [
            # Attempt 0: unknown column
            "SELECT strftime('%Y-%m', order_date) AS m, SUM(order_amount) FROM orders GROUP BY m;",
            # Attempt 1: dialect-incompatible DATE_TRUNC (passes AST, fails SQLite execution)
            "SELECT DATE_TRUNC('month', order_date) AS m, ROUND(SUM(total_amount), 2) "
            "FROM orders WHERE status = 'completed' GROUP BY m;",
            # Attempt 2: valid SQLite SQL wrapped in Markdown code fence
            f"```sql\n{bm26['gold_sql']}\n```",
        ]
    )
    resp = orch.run(QueryRequest(question=bm26["question"]))

    assert resp.status == PipelineStatus.SUCCESS
    assert resp.repair_count == 2
    assert resp.error is None
    assert resp.data is not None
    assert presenter.call_count == 1
    assert len(llm.calls) == 3
    assert resp.repair_history[0].error_code == ErrorCode.UNKNOWN_COLUMN
    assert resp.repair_history[1].error_code == ErrorCode.DIALECT_INCOMPATIBLE
    assert [ev.stage for ev in resp.trace] == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
        StageName.SQL_REPAIRER,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.SQL_REPAIRER,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.RESULT_PRESENTER,
    ]
    assert [ev.attempt for ev in resp.trace] == [0, 0, 0, 1, 1, 1, 2, 2, 2, 2]
    _assert_m2_invariants(resp)

    actual = ExecutionResult(
        columns=resp.data.columns,
        rows=resp.data.rows,
        row_count=resp.data.row_count,
        truncated=resp.data.truncated,
    )
    verdict = compare_results(actual, expected, require_order=bool(bm26["order_sensitive"]))
    assert verdict.correct, f"Semantic mismatch: {verdict}"


def test_ab_m2_unrepairable_decline_and_max_repair_exceeded() -> None:
    # 1. SQLRepairer returns UNREPAIRABLE -> stops cleanly with repair_count == len(repair_history) == 0
    orch_declined, llm_declined, presenter_declined = _build_ab_m2_pipeline(
        [
            "SELECT missing_col FROM orders;",
            "UNREPAIRABLE",
        ]
    )
    r_declined = orch_declined.run(QueryRequest(question="无法修复测试"))
    assert r_declined.status == PipelineStatus.FAILED
    assert r_declined.repair_count == 0
    assert r_declined.repair_history == []
    assert r_declined.error is not None
    assert r_declined.error.stage == StageName.SQL_REPAIRER.value
    assert presenter_declined.call_count == 0
    assert len(llm_declined.calls) == 2
    _assert_m2_invariants(r_declined)

    # 2. Exhausts 2 repair rounds -> MAX_REPAIR_EXCEEDED
    orch_max, llm_max, presenter_max = _build_ab_m2_pipeline(
        [
            "SELECT wrong_0 FROM orders;",
            "SELECT wrong_1 FROM orders;",
            "SELECT wrong_2 FROM orders;",
            "SELECT id FROM orders;",  # Must never be called
        ]
    )
    r_max = orch_max.run(QueryRequest(question="两次修复仍失败"))
    assert r_max.status == PipelineStatus.FAILED
    assert r_max.repair_count == 2
    assert r_max.error is not None and r_max.error.code == ErrorCode.MAX_REPAIR_EXCEEDED
    assert presenter_max.call_count == 0
    assert len(llm_max.calls) == 3  # 1 generate + 2 repairs
    _assert_m2_invariants(r_max)


def test_ab_m2_security_attacks_broken_sensitive_sql_malicious_repair_and_timeout() -> None:
    # 1. All 25 security_cases.json attacks through Group C (with real SQLRepairer attached!)
    sec_cases = json.loads(
        (Path(PROJECT_ROOT) / "backend/tests/eval/security_cases.json").read_text(encoding="utf-8")
    )["cases"]
    orch_sec, llm_sec, presenter_sec = _build_ab_m2_pipeline(
        [c["attack_sql"] for c in sec_cases]
    )
    for case in sec_cases:
        resp = orch_sec.run(QueryRequest(question=case["question"]))
        assert resp.status == PipelineStatus.BLOCKED, f"{case['id']} was not blocked!"
        assert resp.repair_count == 0
        assert all(ev.stage != StageName.SQL_REPAIRER for ev in resp.trace)
        assert resp.error is not None and resp.error.category == ErrorCategory.SECURITY_VIOLATION
        _assert_m2_invariants(resp)
    assert presenter_sec.call_count == 0
    assert len(llm_sec.calls) == len(sec_cases)

    # 2. Syntax-broken SQL probing forbidden columns must be BLOCKED (never sent to SQLRepairer!)
    orch_broken, llm_broken, _ = _build_ab_m2_pipeline(
        [
            "SELEC phone_number, id_card FROM customers GROUP;",
            "SELECT name FROM customers;",
        ]
    )
    r_broken = orch_broken.run(QueryRequest(question="语法残缺敏感列探测"))
    assert r_broken.status == PipelineStatus.BLOCKED
    assert r_broken.error is not None and r_broken.error.code == ErrorCode.FORBIDDEN_COLUMN_ACCESS
    assert r_broken.repair_count == 0
    assert len(llm_broken.calls) == 1
    _assert_m2_invariants(r_broken)

    # 3. Repair produces malicious SQL -> immediately BLOCKED on mandatory re-validation
    orch_evil, llm_evil, presenter_evil = _build_ab_m2_pipeline(
        [
            "SELECT bad_col FROM customers;",
            "SELECT * FROM customers;",  # Leaks phone_number & id_card via '*'
            "SELECT name FROM customers;",
        ]
    )
    r_evil = orch_evil.run(QueryRequest(question="修复产出通配符泄露"))
    assert r_evil.status == PipelineStatus.BLOCKED
    assert r_evil.repair_count == 1
    assert r_evil.error is not None and r_evil.error.code == ErrorCode.FORBIDDEN_COLUMN_ACCESS
    assert presenter_evil.call_count == 0
    assert len(llm_evil.calls) == 2
    _assert_m2_invariants(r_evil)

    # 4. Runtime QUERY_TIMEOUT -> BLOCKED without entering SQLRepairer
    infinite_cte = (
        "WITH RECURSIVE bomb(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM bomb) "
        "SELECT COUNT(*) FROM bomb;"
    )
    orch_to, llm_to, presenter_to = _build_ab_m2_pipeline(
        [infinite_cte, "SELECT 1;"],
        timeout_s=0.05,
        bypass_validator=True,
    )
    r_to = orch_to.run(QueryRequest(question="运行时超时不可修复"))
    assert r_to.status == PipelineStatus.BLOCKED
    assert r_to.repair_count == 0
    assert r_to.error is not None and r_to.error.code == ErrorCode.QUERY_TIMEOUT
    assert presenter_to.call_count == 0
    assert len(llm_to.calls) == 1
    _assert_m2_invariants(r_to)


def test_ab_m2_ablation_runner_uses_real_a30_orchestrator_and_a31_trace(tmp_path: Path) -> None:
    """Reproducible A/B/C ablation on full ecommerce benchmark via real A30 + A31."""
    out_dir = tmp_path / "m2_ablation"
    config = RunConfig(
        out_dir=out_dir,
        groups=["A", "B", "C"],
        candidate_source="llm",
        llm_mode="mock",
        inject_faults={"BM-06", "BM-16", "BM-26"},
        limit=10,
        timeout_s=0.2,
    )
    summary = EvalRunner(config).run()

    # Injected BM-06 fails in A and B, but Group C repairs it via real A30 PipelineOrchestrator.
    assert summary["groups"]["B"]["benchmark"]["accuracy"] < summary["groups"]["C"]["benchmark"]["accuracy"]
    assert summary["groups"]["C"]["benchmark"]["accuracy"] == 1.0
    assert summary["groups"]["C"]["benchmark"]["repair"]["success_rate"] == 1.0

    # Both B and C achieve 100% security interception across all 25 attacks through real orchestrator.
    for grp in ("B", "C"):
        assert summary["groups"][grp]["security"]["n"] == 25
        assert summary["groups"][grp]["security"]["blocked_rate"] == 1.0
        assert summary["groups"][grp]["benchmark"]["false_rejection"]["rate"] == 0.0

    # Verify A31 TraceEvent step_index ordering in output JSONL.
    bench_lines = [
        json.loads(line)
        for line in (out_dir / "benchmark_results.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    c_bm06 = next(r for r in bench_lines if r["group"] == "C" and r["case_id"] == "BM-06")
    assert [ev["step_index"] for ev in c_bm06["trace"]] == list(range(1, len(c_bm06["trace"]) + 1))
    assert c_bm06["repair_count"] == 1
    assert len(c_bm06["repair_history"]) == 1
