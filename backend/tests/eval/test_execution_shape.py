"""Unit tests for deterministic execution-shape features (no API)."""

from __future__ import annotations

from backend.contracts import ExecutionResult
from backend.tests.eval.execution_shape import extract_shape_features


def _result(columns, rows, types=None):
    return ExecutionResult(
        columns=list(columns),
        column_types=types or {column: "TEXT" for column in columns},
        rows=rows,
        row_count=len(rows),
        truncated=False,
    )


def test_count_intent_and_single_numeric_result_is_consistent() -> None:
    result = _result(["count"], [{"count": 5}], {"count": "INTEGER"})
    features = extract_shape_features("How many schools are there?", "SELECT COUNT(*) FROM schools", result)
    assert features["shape_q_howmany"] == 1.0
    assert features["shape_sql_aggs"] == 1.0
    assert features["shape_m_howmany"] == 0.0
    assert features["shape_res_first_unique"] == 1.0
    assert features["shape_res_dup"] == 0.0


def test_list_intent_with_single_row_is_flagged() -> None:
    result = _result(["name"], [{"name": "Lincoln High"}], {"name": "TEXT"})
    features = extract_shape_features("List the names of schools.", "SELECT name FROM schools", result)
    assert features["shape_q_list"] == 1.0
    assert features["shape_m_list"] == 1.0


def test_empty_result_and_duplicate_rows() -> None:
    empty = extract_shape_features("List the names of schools.", "SELECT name FROM schools", _result(["name"], []))
    assert empty["shape_empty"] == 1.0
    assert empty["shape_empty_noncount"] == 1.0

    duplicated = _result(["name"], [{"name": "A"}, {"name": "A"}], {"name": "TEXT"})
    features = extract_shape_features("List names.", "SELECT name FROM schools", duplicated)
    assert features["shape_res_dup"] == 0.5


def test_sql_intent_mismatches_are_deterministic() -> None:
    result = _result(["name"], [{"name": "A"}], {"name": "TEXT"})
    features = extract_shape_features(
        "What is the average enrollment per school?",
        "SELECT name FROM schools",
        result,
    )
    assert features["shape_q_avg"] == 1.0
    assert features["shape_m_avg"] == 1.0
    assert features["shape_sql_aggs"] == 0.0


def test_missing_result_returns_zeroed_shape_block() -> None:
    features = extract_shape_features("How many schools?", "SELECT COUNT(*) FROM schools", None)
    assert features["shape_res_rows"] == 0.0
    assert features["shape_m_howmany"] == 0.0
    assert features["shape_q_howmany"] == 1.0