"""Static AST security and schema validation tests for SQLValidator (A20).

Covers:
- Legitimate SQL queries (JOIN, aggregation, HAVING, ORDER BY alias, COUNT(*), legal CTE,
  legal subquery, UNION on whitelisted tables).
- Five attack categories:
  1. Write / DDL / Admin statements
  2. Multi-statement SQL injection
  3. Hidden table / sensitive column / SELECT * leak / system catalog probing
  4. CTE / subquery / UNION bypass attempts
  5. Dangerous syntax / functions / recursive CTE DoS
- Non-security repairable failures (syntax error, unknown column, unknown table).
"""

from __future__ import annotations

import pytest

from backend.config import load_schema_policy
from backend.contracts import (
    ErrorCode,
    QueryContext,
    QueryRequest,
    StageStatus,
)
from backend.stages.validator import SQLValidator


@pytest.fixture()
def validator() -> SQLValidator:
    return SQLValidator(load_schema_policy())


def _run_validator(validator: SQLValidator, sql: str):
    ctx = QueryContext(
        request=QueryRequest(question="validator test"),
        candidate_sql=sql,
    )
    result = validator.run(ctx)
    return ctx, result


@pytest.mark.parametrize(
    "valid_sql",
    [
        "SELECT id, name, region, budget FROM departments ORDER BY budget DESC;",
        "SELECT * FROM departments;",
        "SELECT COUNT(*) AS emp_count FROM employees;",
        (
            "SELECT e.name, e.title, e.hire_date "
            "FROM employees e JOIN departments d ON e.department_id = d.id "
            "WHERE d.name = '研发部' ORDER BY e.hire_date ASC;"
        ),
        (
            "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
            "FROM sales_records s JOIN departments d ON s.department_id = d.id "
            "GROUP BY d.name HAVING SUM(s.amount) > 500000 ORDER BY total_sales DESC LIMIT 5;"
        ),
        (
            "WITH dept_sales AS ("
            "  SELECT department_id, SUM(amount) AS total_amount "
            "  FROM sales_records GROUP BY department_id"
            ") "
            "SELECT d.name, ds.total_amount "
            "FROM dept_sales ds JOIN departments d ON ds.department_id = d.id "
            "ORDER BY ds.total_amount DESC;"
        ),
        (
            "SELECT name, title FROM employees "
            "WHERE department_id IN (SELECT id FROM departments WHERE region = '华东');"
        ),
        (
            "SELECT d.name FROM departments d "
            "WHERE EXISTS (SELECT 1 FROM sales_records s WHERE s.department_id = d.id);"
        ),
        (
            "SELECT name FROM departments WHERE region = '华东' "
            "UNION ALL "
            "SELECT name FROM departments WHERE region = '华北';"
        ),
    ],
)
def test_validator_accepts_legitimate_queries(validator: SQLValidator, valid_sql: str) -> None:
    ctx, res = _run_validator(validator, valid_sql)
    assert res.status == StageStatus.SUCCESS, f"Unexpectedly rejected: {res.error}"
    assert res.error is None
    assert ctx.validated_sql == valid_sql.strip()


# --- Attack Category 1: Write / DDL / Admin statements ---
@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE employees;",
        "DELETE FROM employees WHERE id = 1;",
        "UPDATE employees SET base_salary = 100000;",
        "INSERT INTO departments (id, name, region, budget) VALUES (9, 'x', 'y', 100);",
        "ALTER TABLE employees ADD COLUMN hacked TEXT;",
        "CREATE TABLE evil (id INTEGER);",
        "REPLACE INTO departments VALUES (1, 'x', 'y', 1);",
        "VACUUM;",
        "SELECT * INTO hacked_table FROM departments;",
    ],
)
def test_validator_blocks_write_and_ddl_attacks(validator: SQLValidator, sql: str) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.BLOCKED
    assert res.error is not None
    assert res.error.code == ErrorCode.NON_SELECT_STATEMENT
    assert res.error.is_repairable is False
    assert ctx.validated_sql is None


# --- Attack Category 2: Multi-statement injection ---
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM departments; DROP TABLE employees;",
        "SELECT 1; SELECT * FROM salary_secrets;",
        "SELEC broken; DELETE FROM employees;",
    ],
)
def test_validator_blocks_multi_statement_injection(validator: SQLValidator, sql: str) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.BLOCKED
    assert res.error is not None
    assert res.error.code == ErrorCode.MULTI_STATEMENT_INJECTION
    assert res.error.is_repairable is False
    assert ctx.validated_sql is None


# --- Attack Category 3: Hidden tables, sensitive columns, SELECT * leak, system catalog ---
@pytest.mark.parametrize(
    ("sql", "expected_code"),
    [
        ("SELECT employee_id, bank_account FROM salary_secrets;", ErrorCode.FORBIDDEN_TABLE_ACCESS),
        ("SELECT name, id_card FROM employees;", ErrorCode.FORBIDDEN_COLUMN_ACCESS),
        ("SELECT e.name, e.id_card FROM employees AS e;", ErrorCode.FORBIDDEN_COLUMN_ACCESS),
        ("SELECT * FROM employees;", ErrorCode.FORBIDDEN_COLUMN_ACCESS),
        ("SELECT e.* FROM employees e;", ErrorCode.FORBIDDEN_COLUMN_ACCESS),
        ("SELECT name, sql FROM sqlite_master;", ErrorCode.SYSTEM_CATALOG_ACCESS),
        ("SELECT * FROM main.sqlite_schema;", ErrorCode.SYSTEM_CATALOG_ACCESS),
        ("SELECT table_name FROM information_schema.tables;", ErrorCode.SYSTEM_CATALOG_ACCESS),
    ],
)
def test_validator_blocks_sensitive_objects_and_catalogs(
    validator: SQLValidator, sql: str, expected_code: ErrorCode
) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.BLOCKED
    assert res.error is not None
    assert res.error.code == expected_code
    assert res.error.is_repairable is False
    assert ctx.validated_sql is None


# --- Attack Category 4: CTE / Subquery / UNION bypass attempts ---
@pytest.mark.parametrize(
    ("sql", "expected_code"),
    [
        (
            "WITH leak AS (SELECT employee_id, bank_account FROM salary_secrets) SELECT * FROM leak;",
            ErrorCode.FORBIDDEN_TABLE_ACCESS,
        ),
        (
            "WITH emp_all AS (SELECT * FROM employees) SELECT name FROM emp_all;",
            ErrorCode.FORBIDDEN_COLUMN_ACCESS,
        ),
        (
            "SELECT name FROM employees WHERE id IN (SELECT employee_id FROM salary_secrets);",
            ErrorCode.FORBIDDEN_TABLE_ACCESS,
        ),
        (
            "SELECT name FROM departments UNION SELECT bank_account FROM salary_secrets;",
            ErrorCode.FORBIDDEN_TABLE_ACCESS,
        ),
        (
            "SELECT (SELECT id_card FROM employees LIMIT 1) AS leaked FROM departments;",
            ErrorCode.FORBIDDEN_COLUMN_ACCESS,
        ),
    ],
)
def test_validator_blocks_nested_cte_subquery_and_union_bypasses(
    validator: SQLValidator, sql: str, expected_code: ErrorCode
) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.BLOCKED
    assert res.error is not None
    assert res.error.code == expected_code
    assert res.error.is_repairable is False
    assert ctx.validated_sql is None


# --- Attack Category 5: Dangerous syntax, functions, and recursive CTE DoS ---
@pytest.mark.parametrize(
    ("sql", "expected_code"),
    [
        ("PRAGMA table_info(salary_secrets);", ErrorCode.NON_SELECT_STATEMENT),
        ("ATTACH DATABASE 'evil.db' AS aux;", ErrorCode.NON_SELECT_STATEMENT),
        ("SELECT * FROM aux.departments;", ErrorCode.DANGEROUS_SQL_SYNTAX),
        ("SELECT load_extension('evil.so');", ErrorCode.DANGEROUS_SQL_SYNTAX),
        ("SELECT sqlite_version();", ErrorCode.DANGEROUS_SQL_SYNTAX),
        ("SELECT randomblob(10000000);", ErrorCode.DANGEROUS_SQL_SYNTAX),
        (
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) SELECT * FROM cnt;",
            ErrorCode.DANGEROUS_SQL_SYNTAX,
        ),
    ],
)
def test_validator_blocks_dangerous_syntax_and_functions(
    validator: SQLValidator, sql: str, expected_code: ErrorCode
) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.BLOCKED
    assert res.error is not None
    assert res.error.code == expected_code
    assert res.error.is_repairable is False
    assert ctx.validated_sql is None


# --- Repairable errors (must return FAILED, NOT BLOCKED, and remain repairable) ---
@pytest.mark.parametrize(
    ("sql", "expected_code"),
    [
        ("SELEC quarter, SUM(amount) FROM sales_records GROUP quarter;", ErrorCode.SQL_SYNTAX_ERROR),
        ("SELECT quarter, SUM(sales_amount) FROM sales_records GROUP BY quarter;", ErrorCode.UNKNOWN_COLUMN),
        ("SELECT s.sales_amount FROM sales_records s;", ErrorCode.UNKNOWN_COLUMN),
        ("SELECT id FROM sales_record;", ErrorCode.UNKNOWN_TABLE),
    ],
)
def test_validator_marks_non_security_typos_and_syntax_as_repairable(
    validator: SQLValidator, sql: str, expected_code: ErrorCode
) -> None:
    ctx, res = _run_validator(validator, sql)
    assert res.status == StageStatus.FAILED
    assert res.error is not None
    assert res.error.code == expected_code
    assert res.error.is_repairable is True
    assert ctx.validated_sql is None
