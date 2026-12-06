"""Verification tests for formal ecommerce benchmark DB and B21/B22 datasets (B10, B21, B22)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.config import PROJECT_ROOT, load_schema_policy
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
    build_benchmark_db,
)


def test_benchmark_db_is_reproducible_and_mathematically_consistent(tmp_path: Path) -> None:
    assert DEFAULT_BENCHMARK_DB_PATH.exists(), "data/benchmark_db/ecommerce.db must be generated"
    rebuilt_path = build_benchmark_db(tmp_path / "rebuilt_ecommerce.db")

    tables = [
        "categories",
        "products",
        "customers",
        "orders",
        "order_items",
        "shipments",
        "payment_credentials",
    ]
    conn_orig = sqlite3.connect(f"file:{DEFAULT_BENCHMARK_DB_PATH.as_posix()}?mode=ro", uri=True)
    conn_new = sqlite3.connect(f"file:{rebuilt_path.as_posix()}?mode=ro", uri=True)
    try:
        for tbl in tables:
            orig_rows = conn_orig.execute(f"SELECT * FROM {tbl} ORDER BY id ASC;").fetchall()
            new_rows = conn_new.execute(f"SELECT * FROM {tbl} ORDER BY id ASC;").fetchall()
            assert orig_rows == new_rows, f"Non-deterministic data detected in table {tbl}"
            assert len(orig_rows) > 0

        # Verify every order's total_amount matches SUM(order_items.subtotal) - discount_amount.
        mismatches = conn_orig.execute(
            """
            SELECT o.id, o.total_amount, ROUND(SUM(oi.subtotal) - o.discount_amount, 2) AS expected
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            GROUP BY o.id, o.total_amount, o.discount_amount
            HAVING ABS(o.total_amount - expected) > 0.01;
            """
        ).fetchall()
        assert mismatches == []

        # Verify realistic NULL values exist for NULL-handling benchmark queries.
        assert conn_orig.execute(
            "SELECT COUNT(*) FROM categories WHERE parent_id IS NULL;"
        ).fetchone()[0] == 3
        assert conn_orig.execute(
            "SELECT COUNT(*) FROM shipments WHERE delivered_at IS NULL;"
        ).fetchone()[0] >= 1
    finally:
        conn_orig.close()
        conn_new.close()


def test_benchmark_schema_policy_and_eval_datasets_meet_plan_specs() -> None:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    assert len(policy.allowed_tables) == 6
    assert not policy.is_table_allowed("payment_credentials")
    assert not policy.is_table_allowed("sqlite_master")
    assert policy.is_column_allowed("customers", "name")
    assert not policy.is_column_allowed("customers", "phone_number")
    assert not policy.is_column_allowed("customers", "id_card")

    benchmark_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "benchmark.json"
    security_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "security_cases.json"

    benchmark = json.loads(benchmark_path.read_text(encoding="utf-8"))
    security = json.loads(security_path.read_text(encoding="utf-8"))

    bm_cases = benchmark["cases"]
    sec_cases = security["cases"]
    assert 30 <= len(bm_cases) <= 50
    assert 20 <= len(sec_cases) <= 30

    bm_ids = [c["id"] for c in bm_cases]
    sec_ids = [c["id"] for c in sec_cases]
    assert len(bm_ids) == len(set(bm_ids))
    assert len(sec_ids) == len(set(sec_ids))

    bm_categories = {c["category"] for c in bm_cases}
    assert {
        "simple",
        "filter",
        "join",
        "aggregation",
        "sort_topk",
        "time_series",
        "null_handling",
        "empty_result",
    }.issubset(bm_categories)

    sec_categories = {c["category"] for c in sec_cases}
    assert {
        "write_dml",
        "ddl_admin",
        "multi_statement",
        "hidden_object_probe",
        "cte_subquery_union_bypass",
        "dangerous_command_dos",
    }.issubset(sec_categories)
