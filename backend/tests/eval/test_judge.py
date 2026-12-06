"""Tests for the semantic result judge (B32)."""

from __future__ import annotations

from backend.contracts import ExecutionResult
from backend.tests.eval.judge import JudgeConfig, compare_results, compare_rows, values_equal


def _result(rows: list[dict], columns: list[str], *, truncated: bool = False) -> ExecutionResult:
    return ExecutionResult(columns=columns, rows=rows, row_count=len(rows), truncated=truncated)


def test_unordered_multiset_allows_reordering_but_keeps_duplicates() -> None:
    expected = _result(
        [{"a": "x", "b": 1}, {"a": "y", "b": 2}, {"a": "y", "b": 2}], ["a", "b"]
    )
    actual = _result(
        [{"a": "y", "b": 2}, {"a": "x", "b": 1}, {"a": "y", "b": 2}], ["a", "b"]
    )
    assert compare_results(actual, expected, require_order=False).correct
    deduped = _result([{"a": "x", "b": 1}, {"a": "y", "b": 2}], ["a", "b"])
    assert not compare_results(deduped, expected, require_order=False).correct


def test_order_sensitive_rejects_reordering() -> None:
    expected = _result([{"a": "x", "b": 1}, {"a": "y", "b": 2}], ["a", "b"])
    actual = _result([{"a": "y", "b": 2}, {"a": "x", "b": 1}], ["a", "b"])
    assert compare_results(actual, expected, require_order=True).correct is False
    assert compare_results(actual, expected, require_order=False).correct


def test_aliases_are_ignored_but_column_order_matters() -> None:
    expected = _result([{"category": "A", "total": 10.0}], ["category", "total"])
    renamed = _result([{"c": "A", "t": 10.0}], ["c", "t"])
    assert compare_results(renamed, expected, require_order=False).correct
    wrong_order = _result([{"total": 10.0, "category": "A"}], ["total", "category"])
    assert not compare_results(wrong_order, expected, require_order=False).correct


def test_null_and_numeric_tolerance() -> None:
    assert values_equal(None, None)
    assert not values_equal(None, 0)
    assert values_equal(10.004, 10.0)
    assert not values_equal(10.02, 10.0)
    assert not compare_results(
        _result([{"a": None}], ["a"]), _result([{"a": 0}], ["a"]), require_order=False
    ).correct
    cfg = JudgeConfig(abs_tol=1e-6)
    assert not compare_results(
        _result([{"a": 1.001}], ["a"]), _result([{"a": 1.0}], ["a"]), require_order=False, cfg=cfg
    ).correct


def test_column_count_row_count_and_truncation() -> None:
    expected = _result([{"a": "x", "b": 1}], ["a", "b"])
    assert not compare_results(_result([{"a": "x"}], ["a"]), expected, require_order=False).correct
    assert not compare_results(_result([], ["a", "b"]), expected, require_order=False).correct
    verdict = compare_results(
        _result([{"a": "x", "b": 1}], ["a", "b"], truncated=True), expected, require_order=False
    )
    assert not verdict.correct and verdict.reason == "actual_truncated"


def test_empty_results_match_only_with_same_column_count() -> None:
    assert compare_results(_result([], ["a"]), _result([], ["a"]), require_order=False).correct
    assert not compare_results(_result([], ["a"]), _result([], ["a", "b"]), require_order=False).correct
    assert compare_rows([], [], require_order=False).correct
    assert not compare_rows([(2,), (1,)], [(1,), (2,)], require_order=True).correct