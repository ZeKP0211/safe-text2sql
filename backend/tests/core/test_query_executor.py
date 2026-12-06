"""Unit tests for QueryExecutor stage and heuristic plan risk warnings (A12 + A22)."""

from __future__ import annotations

from backend.adapters.database import SQLiteAdapter
from backend.config import DEFAULT_DEV_FIXTURE_DB, load_schema_policy
from backend.contracts import (
    ErrorCode,
    QueryContext,
    QueryRequest,
    StageStatus,
)
from backend.stages.executor import QueryExecutor


def test_executor_rejects_missing_validated_sql() -> None:
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=load_schema_policy())
    executor = QueryExecutor(adapter)
    ctx = QueryContext(
        request=QueryRequest(question="test"),
        candidate_sql="SELECT name FROM departments;",
        validated_sql=None,
    )
    res = executor.run(ctx)
    assert res.status == StageStatus.FAILED
    assert res.error is not None
    assert res.error.code == ErrorCode.VALIDATION_ERROR


def test_executor_flags_full_table_scan_cartesian_join_and_truncation() -> None:
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=load_schema_policy())
    executor = QueryExecutor(adapter, default_max_rows=5)

    # 1. Full table scan warning
    ctx_scan = QueryContext(
        request=QueryRequest(question="列出所有部门", max_rows=100),
        validated_sql="SELECT id, name, region FROM departments;",
    )
    res_scan = executor.run(ctx_scan)
    assert res_scan.status == StageStatus.SUCCESS
    assert ctx_scan.execution_result is not None
    assert ctx_scan.execution_result.row_count == 4
    warning_codes = {w.code for w in ctx_scan.risk_warnings}
    assert "FULL_TABLE_SCAN" in warning_codes

    # 2. Cartesian join risk + truncation warning
    ctx_cross = QueryContext(
        request=QueryRequest(question="交叉连接", max_rows=10),
        validated_sql="SELECT d.name AS dept, e.name AS emp FROM departments d CROSS JOIN employees e;",
    )
    res_cross = executor.run(ctx_cross)
    assert res_cross.status == StageStatus.SUCCESS
    assert ctx_cross.execution_result is not None
    # Enforces min(request.max_rows=10, default_max_rows=5) == 5
    assert ctx_cross.execution_result.row_count == 5
    assert ctx_cross.execution_result.truncated is True
    cross_codes = {w.code for w in ctx_cross.risk_warnings}
    assert "CARTESIAN_JOIN_RISK" in cross_codes
    assert "RESULT_TRUNCATED" in cross_codes


def test_executor_handles_empty_result_and_runtime_error_classification() -> None:
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=load_schema_policy())
    executor = QueryExecutor(adapter)

    # Empty result
    ctx_empty = QueryContext(
        request=QueryRequest(question="空结果测试"),
        validated_sql="SELECT name, title FROM employees WHERE department_id = 999;",
    )
    res_empty = executor.run(ctx_empty)
    assert res_empty.status == StageStatus.SUCCESS
    assert ctx_empty.execution_result is not None
    assert ctx_empty.execution_result.row_count == 0
    assert ctx_empty.execution_result.columns == ["name", "title"]

    # Repairable dialect error
    ctx_dialect = QueryContext(
        request=QueryRequest(question="方言错测试"),
        validated_sql="SELECT DATE_TRUNC('quarter', quarter) FROM sales_records;",
    )
    res_dialect = executor.run(ctx_dialect)
    assert res_dialect.status == StageStatus.FAILED
    assert res_dialect.error is not None
    assert res_dialect.error.code == ErrorCode.DIALECT_INCOMPATIBLE
    assert res_dialect.error.is_repairable is True

    # Security authorizer denial -> BLOCKED
    ctx_blocked = QueryContext(
        request=QueryRequest(question="绕过测试"),
        validated_sql="SELECT employee_id, bank_account FROM salary_secrets;",
    )
    res_blocked = executor.run(ctx_blocked)
    assert res_blocked.status == StageStatus.BLOCKED
    assert res_blocked.error is not None
    assert res_blocked.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert res_blocked.error.is_repairable is False
