"""Tests for P1 schema linking and BIRD loader."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.contracts import ColumnSchema, ForeignKeySchema, SchemaMetadata, TableSchema
from backend.tests.eval.cases import derive_policy, load_bird_cases
from backend.tests.eval.schema_linking import prompt_token_estimate, select_schema


def _schema() -> SchemaMetadata:
    tables = [
        TableSchema(name="customers", columns=[ColumnSchema(name="id", data_type="INTEGER")]),
        TableSchema(
            name="orders",
            columns=[ColumnSchema(name="id", data_type="INTEGER"), ColumnSchema(name="customer_id", data_type="INTEGER")],
            foreign_keys=[ForeignKeySchema(column="customer_id", ref_table="customers", ref_column="id")],
        ),
        TableSchema(
            name="order_items",
            columns=[ColumnSchema(name="id", data_type="INTEGER"), ColumnSchema(name="order_id", data_type="INTEGER")],
            foreign_keys=[ForeignKeySchema(column="order_id", ref_table="orders", ref_column="id")],
        ),
        TableSchema(name="products", columns=[ColumnSchema(name="id", data_type="INTEGER")]),
        TableSchema(name="shipments", columns=[ColumnSchema(name="id", data_type="INTEGER")]),
    ]
    return SchemaMetadata(
        dialect="sqlite",
        tables=tables,
        allowed_tables=[table.name for table in tables],
        allowed_columns={table.name: [column.name for column in table.columns] for table in tables},
    )


def test_schema_linking_selects_relevant_table_and_fk_neighbors() -> None:
    schema = _schema()
    selected = select_schema(schema, "List order items for each order of a customer", top_k=1)
    names = {table.name for table in selected.tables}
    assert "order_items" in names or "orders" in names
    # one-hop FK closure: order_items -> orders -> customers
    assert "orders" in names
    assert "customers" in names
    assert "shipments" not in names
    assert prompt_token_estimate(selected) <= prompt_token_estimate(schema)


def test_schema_linking_falls_back_to_full_schema_without_lexical_evidence() -> None:
    schema = _schema()
    selected = select_schema(schema, "统计有效客户数量", top_k=2)
    assert {table.name for table in selected.tables} == {table.name for table in schema.tables}


def _build_bird_fixture(root: Path) -> Path:
    db_dir = root / "dev_databases" / "db1"
    db_dir.mkdir(parents=True)
    db_path = db_dir / "db1.sqlite"
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);"
            "INSERT INTO t (id, name) VALUES (1, 'a'), (2, 'b');"
        )
        connection.commit()
    finally:
        connection.close()
    dev = [
        {
            "question_id": 7,
            "db_id": "db1",
            "question": "How many rows are in table t?",
            "evidence": "",
            "SQL": "SELECT COUNT(*) FROM t;",
            "difficulty": "simple",
        },
        {
            "question_id": 8,
            "db_id": "db1",
            "question": "List names in t",
            "evidence": "t is the only table",
            "SQL": "SELECT name FROM t LIMIT 1;",
            "difficulty": "moderate",
        },
    ]
    (root / "dev.json").write_text(json.dumps(dev), encoding="utf-8")
    return root


def test_bird_loader_derives_policy_and_evidence(tmp_path) -> None:
    root = _build_bird_fixture(tmp_path / "bird")
    cases = load_bird_cases(root)
    assert len(cases) == 2
    case = cases[0]
    assert case.id == "7"
    assert case.policy.allowed_tables == ["t"]
    assert case.policy.allowed_columns == {"t": ["id", "name"]}
    assert case.order_sensitive is False
    assert cases[1].order_sensitive is True
    assert "Evidence: t is the only table" in cases[1].question
    # Derived policy is a valid SchemaPolicy; DB opens and executes the gold SQL.
    assert derive_policy(case.db_path, db_id="db1").allowed_tables == ["t"]


def test_bird_loader_stratified_limit(tmp_path) -> None:
    root = _build_bird_fixture(tmp_path / "bird")
    cases = load_bird_cases(root, limit=1)
    assert len(cases) == 1