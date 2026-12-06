"""Smoke tests for the execution-shape policy trainer (no API, synthetic records)."""

from __future__ import annotations

from backend.tests.eval.shape_policy import evaluate


def _record(case_id: str, db_id: str, *, weak: bool, strong: bool) -> dict:
    return {
        "case_id": case_id,
        "db_id": db_id,
        "question": "How many rows?",
        "difficulty": "simple",
        "features": {
            "initial_valid": 1,
            "initial_tokens": 100,
            "row_count": 1 if weak else 5,
            "col_count": 1,
            "null_ratio": 0.0,
            "question_words": 5,
            "schema_tables": 2,
            "schema_columns": 10,
            "sql_tables": 1,
            "sql_joins": 0,
            "sql_group_by": 0,
            "sql_order_by": 0,
            "sql_limit": 0,
            "sql_aggregates": 1,
            "sql_select_exprs": 1,
            "sql_star": 0,
            "sql_subqueries": 0,
            "contract_violations": 0,
        },
        "shape": {
            "shape_q_howmany": 1.0,
            "shape_res_rows": 1.0 if weak else 5.0,
            "shape_res_cols": 1.0,
            "shape_res_first_unique": 1.0,
            "shape_res_dup": 0.0,
            "shape_m_howmany": 0.0 if weak else 1.0,
            "shape_empty": 0.0,
        },
        "initial": {"correct": weak, "tokens": 100, "valid": True, "error_code": None},
        "actions": {
            "accept": {"available": True, "correct": weak, "cost": 0},
            "escalate": {"available": True, "correct": strong, "cost": 900},
        },
    }


def test_shape_policy_trains_and_reports_all_baselines() -> None:
    records = []
    for db in ("db1", "db2", "db3", "db4"):
        records.append(_record(f"{db}-a", db, weak=True, strong=True))
        records.append(_record(f"{db}-b", db, weak=False, strong=True))
    result = evaluate(records, {}, action="off", cost_weight=0.005, folds=4)
    assert result["n"] == 8
    assert result["policy"]["n"] == 8
    assert result["baselines"]["weak"]["n"] == 8
    assert result["baselines"]["strong_off"]["n"] == 8
    assert result["baselines"]["oracle"]["n"] == 8
    assert result["label"] == "weak_wrong"
    assert result["thresholds_per_fold"]
    assert result["top_features"]
    assert result["paired_vs_strong_off"]["policy_only"] >= 0