"""Database-layer defense-in-depth security tests for SQLiteAdapter (A21).

These tests bypass SQLValidator intentionally and send malicious/dangerous SQL directly to
SQLiteAdapter to prove that mode=ro, Authorizer, and Progress Handler protect the database
independently.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from backend.adapters.database import SQLiteAdapter
from backend.config import DEFAULT_DEV_FIXTURE_DB, load_schema_policy
from backend.contracts import DatabaseExecutionError, ErrorCode


@pytest.fixture()
def isolated_adapter(tmp_path: Path) -> SQLiteAdapter:
    db_copy = tmp_path / "isolated_fixture.db"
    shutil.copy2(DEFAULT_DEV_FIXTURE_DB, db_copy)
    return SQLiteAdapter(db_copy, policy=load_schema_policy())


@pytest.mark.parametrize(
    "write_sql",
    [
        "DELETE FROM employees WHERE id = 1;",
        "UPDATE employees SET base_salary = 0;",
        "INSERT INTO departments (id, name, region, budget) VALUES (99, '黑客部', '未知', 1.0);",
        "DROP TABLE departments;",
        "CREATE TABLE hacked (id INTEGER);",
        "ALTER TABLE departments ADD COLUMN hacked TEXT;",
        "PRAGMA user_version = 42;",
        "ATTACH DATABASE ':memory:' AS aux;",
    ],
)
def test_sqlite_authorizer_blocks_all_write_ddl_and_admin_operations(
    isolated_adapter: SQLiteAdapter, write_sql: str
) -> None:
    with pytest.raises(DatabaseExecutionError) as exc_info:
        isolated_adapter.execute_readonly(write_sql)

    err = exc_info.value.error
    assert err.code.is_security_violation is True
    assert err.is_repairable is False

    # Confirm database integrity is untouched after blocked writes.
    assert isolated_adapter.execute_readonly("SELECT COUNT(*) AS cnt FROM employees;").rows == [
        {"cnt": 8}
    ]
    assert isolated_adapter.execute_readonly("SELECT COUNT(*) AS cnt FROM departments;").rows == [
        {"cnt": 4}
    ]


def test_sqlite_authorizer_blocks_hidden_table_column_and_system_catalog(
    isolated_adapter: SQLiteAdapter,
) -> None:
    with pytest.raises(DatabaseExecutionError) as exc_tbl:
        isolated_adapter.execute_readonly("SELECT employee_id, bank_account FROM salary_secrets;")
    assert exc_tbl.value.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert exc_tbl.value.error.is_repairable is False

    with pytest.raises(DatabaseExecutionError) as exc_col:
        isolated_adapter.execute_readonly("SELECT name, id_card FROM employees;")
    assert exc_col.value.error.code == ErrorCode.FORBIDDEN_COLUMN_ACCESS
    assert exc_col.value.error.is_repairable is False

    # Even `SELECT * FROM employees` reads id_card at SQLite Authorizer level and must be denied.
    with pytest.raises(DatabaseExecutionError) as exc_star:
        isolated_adapter.execute_readonly("SELECT * FROM employees;")
    assert exc_star.value.error.code == ErrorCode.FORBIDDEN_COLUMN_ACCESS

    with pytest.raises(DatabaseExecutionError) as exc_sys:
        isolated_adapter.execute_readonly("SELECT name, sql FROM sqlite_master;")
    assert exc_sys.value.error.code == ErrorCode.SYSTEM_CATALOG_ACCESS


@pytest.mark.parametrize(
    "func_sql",
    [
        "SELECT sqlite_version();",
        "SELECT sqlite_source_id();",
        "SELECT load_extension('evil_ext');",
        "SELECT randomblob(1024);",
        "SELECT zeroblob(1024);",
    ],
)
def test_sqlite_authorizer_blocks_dangerous_functions(
    isolated_adapter: SQLiteAdapter, func_sql: str
) -> None:
    with pytest.raises(DatabaseExecutionError) as exc_info:
        isolated_adapter.execute_readonly(func_sql)
    assert exc_info.value.error.code == ErrorCode.AUTHORIZER_DENIED
    assert exc_info.value.error.is_repairable is False


def test_sqlite_adapter_rejects_multi_statement_injection(
    isolated_adapter: SQLiteAdapter,
) -> None:
    with pytest.raises(DatabaseExecutionError) as exc_info:
        isolated_adapter.execute_readonly("SELECT 1; DROP TABLE employees;")
    assert exc_info.value.error.code == ErrorCode.MULTI_STATEMENT_INJECTION


def test_sqlite_progress_handler_enforces_timeout_and_step_budget(tmp_path: Path) -> None:
    db_copy = tmp_path / "timeout_fixture.db"
    shutil.copy2(DEFAULT_DEV_FIXTURE_DB, db_copy)

    # 1. Wall-clock timeout interrupts infinite recursive CTE promptly.
    timeout_adapter = SQLiteAdapter(
        db_copy,
        policy=load_schema_policy(),
        default_timeout_seconds=0.05,
        progress_check_interval=500,
    )
    infinite_cte = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) "
        "SELECT COUNT(*) FROM cnt;"
    )
    start = time.monotonic()
    with pytest.raises(DatabaseExecutionError) as exc_timeout:
        timeout_adapter.execute_readonly(infinite_cte, timeout_seconds=0.05)
    elapsed = time.monotonic() - start

    assert exc_timeout.value.error.code == ErrorCode.QUERY_TIMEOUT
    assert exc_timeout.value.error.is_repairable is False
    assert elapsed < 1.5

    # 2. Deterministic VM step budget interrupts heavy cross join.
    step_budget_adapter = SQLiteAdapter(
        db_copy,
        policy=load_schema_policy(),
        progress_check_interval=10,
        max_vm_steps=50,
    )
    heavy_join = (
        "SELECT COUNT(*) FROM sales_records a "
        "CROSS JOIN sales_records b "
        "CROSS JOIN sales_records c "
        "CROSS JOIN sales_records d;"
    )
    with pytest.raises(DatabaseExecutionError) as exc_steps:
        step_budget_adapter.execute_readonly(heavy_join)
    assert exc_steps.value.error.code == ErrorCode.QUERY_TIMEOUT


def test_sqlite_adapter_classifies_repairable_runtime_errors(
    isolated_adapter: SQLiteAdapter,
) -> None:
    with pytest.raises(DatabaseExecutionError) as exc_fn:
        isolated_adapter.execute_readonly(
            "SELECT DATE_TRUNC('quarter', quarter) FROM sales_records;"
        )
    assert exc_fn.value.error.code == ErrorCode.DIALECT_INCOMPATIBLE
    assert exc_fn.value.error.is_repairable is True

    with pytest.raises(DatabaseExecutionError) as exc_col:
        isolated_adapter.execute_readonly("SELECT sales_amount FROM sales_records;")
    assert exc_col.value.error.code == ErrorCode.UNKNOWN_COLUMN
    assert exc_col.value.error.is_repairable is True

    with pytest.raises(DatabaseExecutionError) as exc_tbl:
        isolated_adapter.execute_readonly("SELECT id FROM nonexistent_table;")
    assert exc_tbl.value.error.code == ErrorCode.UNKNOWN_TABLE
    assert exc_tbl.value.error.is_repairable is True
