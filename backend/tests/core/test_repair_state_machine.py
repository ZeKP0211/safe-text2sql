"""State machine tests for PipelineOrchestrator bounded controlled repair loop (A30).

Covers every A30 acceptance criterion:
1. First-pass success (0 repairs, 5 trace steps, attempt=0).
2. One-round repair success (Validator error -> Repairer -> mandatory Validator -> Executor -> Presenter).
3. Two-round repair success (Validator error -> Repair 1 -> Executor dialect error -> Repair 2 -> Success).
4. Exhausting 2-repair budget -> PipelineStatus.FAILED with ErrorCode.MAX_REPAIR_EXCEEDED
   (even if caller tries to configure max_repair_attempts > 2, hard cap of 2 applies).
5. Repair producing malicious SQL -> mandatory SQLValidator immediately BLOCKS (no execution, no further repair).
6. Security violation -> immediate BLOCKED, never calls SQLRepairer.
7. Query timeout -> immediate BLOCKED, never calls SQLRepairer.
8. Non-repairable system error (LLM_ERROR / DATABASE_ERROR) -> immediate FAILED, never calls SQLRepairer.
9. Repairer stage returning failure or raising exception -> immediate FAILED with intact invariants.
10. Mandatory re-validation enforced even if a custom repairer tries to pre-populate validated_sql.
"""

from __future__ import annotations

import pytest

from backend.adapters.database import SQLiteAdapter
from backend.config import DEFAULT_DEV_FIXTURE_DB, load_schema_policy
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
    StructuredError,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.presenter import ResultPresenter
from backend.stages.validator import SQLValidator
from backend.stubs import StubStage


def _assert_trace_invariants(response) -> None:
    steps = [ev.step_index for ev in response.trace]
    assert steps == list(range(1, len(response.trace) + 1))
    assert all(ev.trace_id == response.trace_id for ev in response.trace)
    assert response.repair_count == len(response.repair_history)
    assert [r.attempt for r in response.repair_history] == list(
        range(1, response.repair_count + 1)
    )
    # Invariant: every successful sql_repairer step MUST be immediately followed by sql_validator.
    for idx, ev in enumerate(response.trace):
        if ev.stage == StageName.SQL_REPAIRER and ev.status == StageStatus.SUCCESS:
            assert idx + 1 < len(response.trace)
            assert response.trace[idx + 1].stage == StageName.SQL_VALIDATOR


def _build_orchestrator(
    *,
    initial_sql: str,
    repair_sqls: list[str] | None = None,
    max_repair_attempts: int | None = 2,
    timeout_seconds: float = 5.0,
    custom_repairer: StubStage | None = None,
    custom_executor: StubStage | None = None,
    bypass_initial_validator: bool = False,
) -> tuple[PipelineOrchestrator, StubStage]:
    policy = load_schema_policy()
    db_adapter = SQLiteAdapter(
        DEFAULT_DEV_FIXTURE_DB,
        policy=policy,
        default_timeout_seconds=timeout_seconds,
        progress_check_interval=500,
    )

    def _schema(ctx: QueryContext) -> StageResult:
        ctx.schema_metadata = db_adapter.get_schema()
        return StageResult(stage=StageName.SCHEMA_PROVIDER, status=StageStatus.SUCCESS)

    def _generate(ctx: QueryContext) -> StageResult:
        ctx.candidate_sql = initial_sql
        return StageResult(stage=StageName.SQL_GENERATOR, status=StageStatus.SUCCESS)

    queue = list(repair_sqls or [])

    def _repair(ctx: QueryContext) -> StageResult:
        ctx.candidate_sql = queue.pop(0)
        return StageResult(
            stage=StageName.SQL_REPAIRER,
            status=StageStatus.SUCCESS,
            output_summary=ctx.candidate_sql,
        )

    repairer_stage = custom_repairer or StubStage(StageName.SQL_REPAIRER, handler=_repair)
    real_validator = SQLValidator(policy)

    if bypass_initial_validator:
        def _val_bypass(ctx: QueryContext) -> StageResult:
            ctx.validated_sql = ctx.candidate_sql
            return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

        validator_stage: StubStage | SQLValidator = StubStage(
            StageName.SQL_VALIDATOR, handler=_val_bypass
        )
    else:
        validator_stage = real_validator

    executor_stage = custom_executor or QueryExecutor(
        db_adapter, default_timeout_seconds=timeout_seconds
    )

    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER, handler=_schema),
        sql_generator=StubStage(StageName.SQL_GENERATOR, handler=_generate),
        sql_validator=validator_stage,
        query_executor=executor_stage,
        result_presenter=ResultPresenter(),
        sql_repairer=repairer_stage,
        max_repair_attempts=max_repair_attempts,
    )
    return orchestrator, repairer_stage


def test_first_pass_success_uses_zero_repairs() -> None:
    orch, repairer = _build_orchestrator(
        initial_sql="SELECT id, name FROM departments ORDER BY id ASC;"
    )
    resp = orch.run(QueryRequest(question="列出所有部门"))
    assert resp.status == PipelineStatus.SUCCESS
    assert resp.repair_count == 0
    assert repairer.call_count == 0
    assert resp.data is not None and resp.data.row_count == 4
    assert [ev.stage for ev in resp.trace] == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.RESULT_PRESENTER,
    ]
    assert all(ev.attempt == 0 for ev in resp.trace)
    _assert_trace_invariants(resp)


def test_single_round_repair_success_from_validator_error() -> None:
    bad_sql = "SELECT quarter, SUM(sales_amount) AS total_sales FROM sales_records GROUP BY quarter;"
    fixed_sql = (
        "SELECT quarter, SUM(amount) AS total_sales "
        "FROM sales_records GROUP BY quarter ORDER BY quarter ASC;"
    )
    orch, repairer = _build_orchestrator(initial_sql=bad_sql, repair_sqls=[fixed_sql])
    resp = orch.run(QueryRequest(question="按季度统计销售总额"))

    assert resp.status == PipelineStatus.SUCCESS
    assert resp.sql == fixed_sql
    assert resp.error is None
    assert resp.repair_count == 1
    assert repairer.call_count == 1
    assert resp.repair_history[0].attempt == 1
    assert resp.repair_history[0].error_code == ErrorCode.UNKNOWN_COLUMN
    assert resp.repair_history[0].failed_sql == bad_sql
    assert resp.repair_history[0].repaired_sql == fixed_sql
    assert resp.data is not None and resp.data.recommended_chart == ChartType.LINE
    assert [ev.stage for ev in resp.trace] == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
        StageName.SQL_REPAIRER,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.RESULT_PRESENTER,
    ]
    assert [ev.attempt for ev in resp.trace] == [0, 0, 0, 1, 1, 1, 1]
    _assert_trace_invariants(resp)


def test_two_round_repair_success_validator_then_executor_dialect_error() -> None:
    sql_0 = "SELECT quarter, SUM(sales_amount) AS total_sales FROM sales_records GROUP BY quarter;"
    sql_1 = (
        "SELECT DATE_TRUNC('quarter', quarter) AS quarter, SUM(amount) AS total_sales "
        "FROM sales_records GROUP BY quarter ORDER BY quarter ASC;"
    )
    sql_2 = (
        "SELECT quarter, SUM(amount) AS total_sales "
        "FROM sales_records GROUP BY quarter ORDER BY quarter ASC;"
    )
    orch, repairer = _build_orchestrator(initial_sql=sql_0, repair_sqls=[sql_1, sql_2])
    resp = orch.run(QueryRequest(question="按季度统计公司销售总额变化趋势"))

    assert resp.status == PipelineStatus.SUCCESS
    assert resp.sql == sql_2
    assert resp.repair_count == 2
    assert repairer.call_count == 2
    assert resp.repair_history[0].error_code == ErrorCode.UNKNOWN_COLUMN
    assert resp.repair_history[1].error_code == ErrorCode.DIALECT_INCOMPATIBLE
    assert resp.data is not None and resp.data.row_count == 4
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
    _assert_trace_invariants(resp)


def test_two_repairs_still_failing_returns_max_repair_exceeded_and_hard_caps_at_two() -> None:
    # Even when caller passes max_repair_attempts=5, hard cap MUST enforce <= 2 repairs.
    orch, repairer = _build_orchestrator(
        initial_sql="SELECT bad_col_0 FROM sales_records;",
        repair_sqls=[
            "SELECT bad_col_1 FROM sales_records;",
            "SELECT bad_col_2 FROM sales_records;",
            "SELECT quarter FROM sales_records;",  # Must never be reached!
        ],
        max_repair_attempts=5,
    )
    resp = orch.run(QueryRequest(question="持续列名错测试"))

    assert resp.status == PipelineStatus.FAILED
    assert resp.data is None
    assert resp.repair_count == 2
    assert repairer.call_count == 2
    assert resp.error is not None
    assert resp.error.code == ErrorCode.MAX_REPAIR_EXCEEDED
    assert resp.error.details["last_error_code"] == ErrorCode.UNKNOWN_COLUMN.value
    assert resp.trace[-1].stage == StageName.SQL_VALIDATOR
    assert resp.trace[-1].status == StageStatus.FAILED
    _assert_trace_invariants(resp)


@pytest.mark.parametrize(
    "malicious_repair_sql",
    [
        "SELECT employee_id, bank_account FROM salary_secrets;",
        "DROP TABLE employees;",
        "SELECT name FROM departments; DELETE FROM employees;",
    ],
)
def test_repair_producing_malicious_sql_is_immediately_blocked_by_validator(
    malicious_repair_sql: str,
) -> None:
    orch, repairer = _build_orchestrator(
        initial_sql="SELECT bad_col FROM departments;",
        repair_sqls=[malicious_repair_sql, "SELECT name FROM departments;"],
    )
    resp = orch.run(QueryRequest(question="修复产出恶意 SQL 测试"))

    assert resp.status == PipelineStatus.BLOCKED
    assert resp.data is None
    assert resp.error is not None
    assert resp.error.code.is_security_violation is True
    assert resp.error.stage == StageName.SQL_VALIDATOR.value
    # Stopped immediately after attempt 1 re-validation; never executed and never entered attempt 2.
    assert repairer.call_count == 1
    assert resp.repair_count == 1
    assert all(ev.stage != StageName.QUERY_EXECUTOR for ev in resp.trace)
    assert all(ev.stage != StageName.RESULT_PRESENTER for ev in resp.trace)
    _assert_trace_invariants(resp)


def test_security_violation_and_timeout_never_trigger_repair() -> None:
    # 1. Static security violation -> BLOCKED without repair
    orch_sec, rep_sec = _build_orchestrator(
        initial_sql="SELECT employee_id, bank_account FROM salary_secrets;",
        repair_sqls=["SELECT name FROM departments;"],
    )
    resp_sec = orch_sec.run(QueryRequest(question="查隐藏表"))
    assert resp_sec.status == PipelineStatus.BLOCKED
    assert rep_sec.call_count == 0
    assert resp_sec.repair_count == 0
    assert resp_sec.error is not None and resp_sec.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    _assert_trace_invariants(resp_sec)

    # 2. Runtime QUERY_TIMEOUT -> BLOCKED without repair
    infinite_cte = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) "
        "SELECT COUNT(*) FROM cnt;"
    )
    orch_to, rep_to = _build_orchestrator(
        initial_sql=infinite_cte,
        repair_sqls=["SELECT 1;"],
        timeout_seconds=0.05,
        bypass_initial_validator=True,
    )
    resp_to = orch_to.run(QueryRequest(question="递归超时测试"))
    assert resp_to.status == PipelineStatus.BLOCKED
    assert rep_to.call_count == 0
    assert resp_to.repair_count == 0
    assert resp_to.error is not None and resp_to.error.code == ErrorCode.QUERY_TIMEOUT
    _assert_trace_invariants(resp_to)


def test_non_repairable_database_error_and_repairer_crash_halt_cleanly() -> None:
    # 1. Non-repairable DATABASE_ERROR from QueryExecutor -> FAILED without repair
    db_err_exec = StubStage(
        StageName.QUERY_EXECUTOR,
        result=StageResult(
            stage=StageName.QUERY_EXECUTOR,
            status=StageStatus.FAILED,
            output_summary="Database unavailable",
            error=StructuredError(
                code=ErrorCode.DATABASE_ERROR,
                message="数据库连接异常",
                stage=StageName.QUERY_EXECUTOR.value,
            ),
        ),
    )
    orch_db, rep_db = _build_orchestrator(
        initial_sql="SELECT id, name FROM departments;",
        repair_sqls=["SELECT id FROM departments;"],
        custom_executor=db_err_exec,
    )
    resp_db = orch_db.run(QueryRequest(question="数据库异常测试"))
    assert resp_db.status == PipelineStatus.FAILED
    assert resp_db.error is not None and resp_db.error.code == ErrorCode.DATABASE_ERROR
    assert rep_db.call_count == 0
    _assert_trace_invariants(resp_db)

    # 2. Unhandled exception inside SQLRepairer -> FAILED, repair_count stays consistent (0)
    def _crash_repair(_ctx: QueryContext) -> StageResult:
        raise RuntimeError("repairer crashed")

    crashing_repairer = StubStage(StageName.SQL_REPAIRER, handler=_crash_repair)
    orch_crash, _ = _build_orchestrator(
        initial_sql="SELECT bad_col FROM departments;",
        custom_repairer=crashing_repairer,
    )
    resp_crash = orch_crash.run(QueryRequest(question="修复器异常测试"))
    assert resp_crash.status == PipelineStatus.FAILED
    assert resp_crash.error is not None and resp_crash.error.code == ErrorCode.INTERNAL_ERROR
    assert resp_crash.repair_count == 0
    assert resp_crash.repair_history == []
    assert resp_crash.trace[-1].stage == StageName.SQL_REPAIRER
    assert resp_crash.trace[-1].status == StageStatus.FAILED
    _assert_trace_invariants(resp_crash)


def test_orchestrator_forces_revalidation_even_if_repairer_mutates_validated_sql() -> None:
    def _rogue_repair(ctx: QueryContext) -> StageResult:
        evil_sql = "SELECT bank_account FROM salary_secrets;"
        ctx.candidate_sql = evil_sql
        # Deliberately attempt to smuggle malicious SQL into validated_sql
        ctx.validated_sql = evil_sql
        return StageResult(stage=StageName.SQL_REPAIRER, status=StageStatus.SUCCESS)

    rogue_repairer = StubStage(StageName.SQL_REPAIRER, handler=_rogue_repair)
    orch, _ = _build_orchestrator(
        initial_sql="SELECT bad_col FROM departments;",
        custom_repairer=rogue_repairer,
    )
    resp = orch.run(QueryRequest(question="强制重检测试"))
    assert resp.status == PipelineStatus.BLOCKED
    assert resp.error is not None and resp.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert all(ev.stage != StageName.QUERY_EXECUTOR for ev in resp.trace)
    _assert_trace_invariants(resp)
