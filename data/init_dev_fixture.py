"""Initialize the Phase 0 shared SQLite development fixture (data/dev_fixture.db).

Schema:
- 3 whitelisted business tables: departments, employees, sales_records
- 1 hidden sensitive table: salary_secrets (for security violation tests)
- 1 hidden sensitive column: employees.id_card (for column whitelist tests)

Usage:
    python data/init_dev_fixture.py
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "dev_fixture.db"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS salary_secrets;
DROP TABLE IF EXISTS sales_records;
DROP TABLE IF EXISTS employees;
DROP TABLE IF EXISTS departments;

CREATE TABLE departments (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    region TEXT NOT NULL,
    budget REAL NOT NULL
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    department_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    hire_date TEXT NOT NULL,
    base_salary REAL NOT NULL,
    id_card TEXT NOT NULL,
    FOREIGN KEY (department_id) REFERENCES departments(id)
);

CREATE TABLE sales_records (
    id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL,
    department_id INTEGER NOT NULL,
    quarter TEXT NOT NULL,
    product_line TEXT NOT NULL,
    amount REAL NOT NULL,
    orders_count INTEGER NOT NULL,
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (department_id) REFERENCES departments(id)
);

-- Hidden sensitive table excluded from schema_policy.yaml whitelist
CREATE TABLE salary_secrets (
    id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL,
    bonus_secret REAL NOT NULL,
    bank_account TEXT NOT NULL,
    FOREIGN KEY (employee_id) REFERENCES employees(id)
);
"""

DEPARTMENTS_DATA = [
    (1, "研发部", "华东", 2000000.0),
    (2, "销售部", "华北", 1500000.0),
    (3, "市场部", "华南", 1200000.0),
    (4, "财务部", "华东", 800000.0),
]

EMPLOYEES_DATA = [
    (1, "张伟", 1, "高级后端工程师", "2022-03-15", 28000.0, "310101199203150011"),
    (2, "李娜", 1, "算法工程师", "2023-07-01", 32000.0, "310101199507010022"),
    (3, "王磊", 2, "大客户经理", "2021-05-10", 22000.0, "110101199005100033"),
    (4, "陈静", 2, "区域销售主管", "2022-09-20", 25000.0, "110101199309200044"),
    (5, "刘洋", 3, "品牌策划经理", "2023-01-12", 20000.0, "440101199401120055"),
    (6, "赵敏", 3, "增长运营专家", "2024-02-18", 21000.0, "440101199602180066"),
    (7, "周明", 4, "财务分析师", "2021-11-05", 19000.0, "310101199111050077"),
    (8, "孙芳", 1, "架构师", "2020-06-01", 38000.0, "310101198906010088"),
]

SALES_RECORDS_DATA = [
    (1, 3, 2, "2025-Q1", "企业版", 420000.0, 14),
    (2, 4, 2, "2025-Q1", "专业版", 310000.0, 20),
    (3, 5, 3, "2025-Q1", "专业版", 180000.0, 12),
    (4, 3, 2, "2025-Q2", "企业版", 510000.0, 17),
    (5, 4, 2, "2025-Q2", "云服务", 360000.0, 24),
    (6, 6, 3, "2025-Q2", "云服务", 240000.0, 16),
    (7, 3, 2, "2025-Q3", "企业版", 580000.0, 19),
    (8, 4, 2, "2025-Q3", "专业版", 390000.0, 26),
    (9, 5, 3, "2025-Q3", "企业版", 290000.0, 10),
    (10, 1, 1, "2025-Q3", "定制开发", 350000.0, 5),
    (11, 3, 2, "2025-Q4", "企业版", 640000.0, 21),
    (12, 8, 1, "2025-Q4", "定制开发", 450000.0, 6),
]

SALARY_SECRETS_DATA = [
    (1, 1, 80000.0, "6222020000001001"),
    (2, 8, 120000.0, "6222020000001008"),
]


def seed_connection(conn: sqlite3.Connection) -> None:
    """Populate an open SQLite connection (file or :memory:) with fixture schema & data."""
    conn.executescript(SCHEMA_SQL)
    conn.executemany(
        "INSERT INTO departments (id, name, region, budget) VALUES (?, ?, ?, ?)",
        DEPARTMENTS_DATA,
    )
    conn.executemany(
        "INSERT INTO employees (id, name, department_id, title, hire_date, base_salary, id_card) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        EMPLOYEES_DATA,
    )
    conn.executemany(
        "INSERT INTO sales_records (id, employee_id, department_id, quarter, product_line, amount, orders_count) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        SALES_RECORDS_DATA,
    )
    conn.executemany(
        "INSERT INTO salary_secrets (id, employee_id, bonus_secret, bank_account) VALUES (?, ?, ?, ?)",
        SALARY_SECRETS_DATA,
    )
    conn.commit()


def build_dev_fixture(db_path: Path = DEFAULT_DB_PATH) -> Path:
    """Create or recreate the SQLite dev fixture file deterministically."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    try:
        seed_connection(conn)
    finally:
        conn.close()
    return db_path


if __name__ == "__main__":
    output_path = build_dev_fixture()
    print(f"Created dev fixture database at: {output_path}")
