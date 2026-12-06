"""Tests for trace features, cost accounting and policy training (no API)."""

from __future__ import annotations

from backend.tests.eval.trace_policy import (
    _baseline,
    _encode,
    _oracle,
    _sql_features,
    train_and_evaluate,
)


def _record(case_id: str, db_id: str, *, initial_correct: bool, repair_correct: bool,
            resample_correct: bool, escalate_correct: bool) -> dict:
    features = {
        "question_chars": 50,
        "question_words": 8,
        "is_complex": 1,
        "schema_tables": 4,
        "schema_columns": 20,
        "schema_fks": 3,
        "full_tables": 6,
        "initial_valid": 1,
        "initial_correct": int(initial_correct),
        "initial_error": "NONE",
        "initial_error_stage": "NONE",
        "initial_tokens": 100,
        "initial_model_ms": 500.0,
        "initial_tool_ms": 1.0,
        "probe_valid": 1,
        "probe_error": "NONE",
        "agreement": 0,
        "probe_differs": 1,
        "row_count": 5,
        "col_count": 2,
        "truncated": 0,
        "null_ratio": 0.0,
        "contract_violations": 0,
        "sql_tables": 2,
        "sql_joins": 1,
        "sql_group_by": 0,
        "sql_order_by": 1,
        "sql_limit": 0,
        "sql_subqueries": 0,
        "sql_aggregates": 0,
        "sql_select_exprs": 2,
        "sql_star": 0,
        "initial_trace_generate_ms": 400.0,
        "initial_trace_validate_ms": 1.0,
        "initial_trace_execute_ms": 1.0,
        "initial_trace_total_ms": 402.0,
        "initial_trace_errors": 0,
        "probe_trace_generate_ms": 400.0,
        "probe_trace_validate_ms": 1.0,
        "probe_trace_execute_ms": 1.0,
        "probe_trace_total_ms": 402.0,
        "probe_trace_errors": 0,
    }
    return {
        "case_id": case_id,
        "db_id": db_id,
        "difficulty": "simple",
        "question": "q",
        "features": features,
        "initial": {"correct": initial_correct, "tokens": 100, "valid": True, "error_code": None},
        "probe": {"correct": True, "tokens": 100},
        "observation_cost": 200,
        "actions": {
            "accept": {"available": True, "correct": initial_correct, "cost": 0},
            "repair": {"available": True, "correct": repair_correct, "cost": 120},
            "resample": {"available": True, "correct": resample_correct, "cost": 110},
            "escalate": {"available": True, "correct": escalate_correct, "cost": 1200},
        },
    }


def test_sql_features_and_encoding_exclude_labels() -> None:
    features = _sql_features("SELECT c.name, SUM(o.amount) FROM orders o JOIN customers c ON c.id=o.cid GROUP BY c.name LIMIT 5")
    assert features["sql_joins"] == 1
    assert features["sql_group_by"] == 1
    assert features["sql_limit"] == 1
    assert features["sql_aggregates"] == 1

    records = [
        _record("q1", "db1", initial_correct=True, repair_correct=True, resample_correct=True, escalate_correct=True),
        _record("q2", "db2", initial_correct=False, repair_correct=False, resample_correct=True, escalate_correct=True),
    ]
    rows, names = _encode(records)
    assert len(rows) == 2
    assert "initial_correct" not in names
    assert names.count("agreement") == 1


def test_baselines_and_oracle_prefer_cheap_correct_action() -> None:
    record = _record("q1", "db1", initial_correct=True, repair_correct=True, resample_correct=True, escalate_correct=True)
    correct, cost, action = _oracle(record)
    assert correct and action == "accept" and cost == 200
    correct, cost, action = _baseline(record, "strong")
    assert correct and action == "escalate" and cost == 1200

    wrong = _record("q2", "db1", initial_correct=False, repair_correct=True, resample_correct=False, escalate_correct=True)
    correct, cost, action = _oracle(wrong)
    assert correct and action == "repair" and cost == 220


def test_policy_training_runs_with_grouped_split() -> None:
    records = []
    for db in ("db1", "db2", "db3", "db4"):
        records.append(_record(f"{db}-a", db, initial_correct=True, repair_correct=True,
                               resample_correct=True, escalate_correct=True))
        records.append(_record(f"{db}-b", db, initial_correct=False, repair_correct=True,
                               resample_correct=True, escalate_correct=True))
    result = train_and_evaluate(records, cost_scale=0.05, folds=4)
    assert result["n"] == 8
    assert result["policy"]["n"] == 8
    assert result["baselines"]["weak"]["n"] == 8
    assert result["policy"]["accuracy"] is not None