"""Unit tests for SQLiteAdapter basic read-only, schema, and lifecycle guarantees (A10 + A21)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from backend.adapters.database import SQLiteAdapter
from backend.config import DEFAULT_DEV_FIXTURE_DB, load_schema_policy
from backend.contracts import BaseDatabaseAdapter, DatabaseExecutionError, ErrorCode


def test_sqlite_adapter_implements_contract_and_reads_whitelisted_schema() -> None:
    policy = load_schema_policy()
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=policy)
    assert isinstance(adapter, BaseDatabaseAdapter)
    assert adapter.dialect == "sqlite"

    schema = adapter.get_schema()
    assert set(schema.allowed_tables) == {"departments", "employees", "sales_records"}
    assert "salary_secrets" not in schema.allowed_tables
    assert "id_card" not in schema.allowed_columns["employees"]

    # Foreign keys must reference only whitelisted tables.
    emp_table = next(t for t in schema.tables if t.name == "employees")
    assert any(
        fk.column == "department_id" and fk.ref_table == "departments" and fk.ref_column == "id"
        for fk in emp_table.foreign_keys
    )
    assert "TABLE employees" in schema.to_prompt_text()
    assert "salary_secrets" not in schema.to_prompt_text()
    assert "id_card" not in schema.to_prompt_text()


def test_sqlite_adapter_get_schema_case_insensitive_explicit_filters() -> None:
    policy = load_schema_policy()
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=policy)
    schema = adapter.get_schema(
        allowed_tables=["EMPLOYEES", "salary_secrets"],
        allowed_columns={"EMPLOYEES": ["ID", "NAME", "ID_CARD"]},
    )
    # Forbidden table and forbidden column must remain excluded even if explicitly requested.
    assert schema.allowed_tables == ["employees"]
    assert schema.allowed_columns == {"employees": ["id", "name"]}


def test_sqlite_adapter_readonly_query_empty_null_and_truncation() -> None:
    policy = load_schema_policy()
    adapter = SQLiteAdapter(DEFAULT_DEV_FIXTURE_DB, policy=policy)

    # Aggregation query
    res = adapter.execute_readonly(
        "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
        "FROM sales_records s JOIN departments d ON s.department_id = d.id "
        "GROUP BY d.name ORDER BY total_sales DESC;"
    )
    assert res.row_count == 3
    assert res.truncated is False
    assert res.column_types == {"department_name": "TEXT", "total_sales": "REAL"}
    assert res.rows[0] == {"department_name": "销售部", "total_sales": 3210000.0}
    assert len(res.explain_plan) >= 1

    # Empty result preserves columns and marks UNKNOWN column types cleanly
    empty = adapter.execute_readonly(
        "SELECT name, title FROM employees WHERE name = '不存在员工';"
    )
    assert empty.row_count == 0
    assert empty.rows == []
    assert empty.columns == ["name", "title"]
    assert empty.column_types == {"name": "UNKNOWN", "title": "UNKNOWN"}
    assert empty.truncated is False

    # NULL value preservation
    null_res = adapter.execute_readonly("SELECT id, NULL AS optional_note FROM departments LIMIT 2;")
    assert null_res.row_count == 2
    assert all(row["optional_note"] is None for row in null_res.rows)
    assert null_res.column_types == {"id": "INTEGER", "optional_note": "UNKNOWN"}

    # Row limit truncation
    truncated = adapter.execute_readonly("SELECT id, name FROM employees ORDER BY id ASC;", max_rows=2)
    assert truncated.row_count == 2
    assert truncated.truncated is True


def test_sqlite_adapter_releases_connection_and_handles_missing_db(tmp_path: Path) -> None:
    # Missing DB file raises sanitized DATABASE_ERROR
    missing = SQLiteAdapter(tmp_path / "does_not_exist.db")
    with pytest.raises(DatabaseExecutionError) as exc_info:
        missing.execute_readonly("SELECT 1;")
    assert exc_info.value.error.code == ErrorCode.DATABASE_ERROR

    # Copy fixture to temp path, query multiple times, then unlink (verifies no leaked file locks on Windows).
    temp_db = tmp_path / "temp_fixture.db"
    shutil.copy2(DEFAULT_DEV_FIXTURE_DB, temp_db)
    adapter = SQLiteAdapter(temp_db, policy=load_schema_policy())
    assert adapter.execute_readonly("SELECT COUNT(*) AS cnt FROM departments;").rows == [{"cnt": 4}]
    assert len(adapter.explain("SELECT name FROM departments;")) >= 1
    temp_db.unlink()
    assert not temp_db.exists()
