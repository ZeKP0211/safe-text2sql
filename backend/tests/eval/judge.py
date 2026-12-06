"""Semantic-correctness judge (B32) for execution results.

Compares the candidate's ``ExecutionResult`` against the reference result produced by the
gold SQL. Rules:
- Column count must match; column names are NOT compared (aliases may differ), values are
  compared positionally.
- ``order_sensitive=false`` compares row multisets (row reordering is accepted, duplicates kept);
  ``order_sensitive=true`` compares row sequences.
- NULL equals only NULL; numeric values use absolute/relative tolerance (default 0.01 CNY).
- An actual result truncated by the row cap while the reference is not ⇒ incorrect.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from backend.contracts import ExecutionResult


@dataclass(frozen=True)
class JudgeConfig:
    abs_tol: float = 0.01
    rel_tol: float = 1e-9


@dataclass(frozen=True)
class Verdict:
    correct: bool
    reason: str = ""
    detail: str = ""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def values_equal(actual: Any, expected: Any, cfg: JudgeConfig = JudgeConfig()) -> bool:
    if actual is None or expected is None:
        return actual is None and expected is None
    if _is_number(actual) and _is_number(expected):
        a, e = float(actual), float(expected)
        if math.isnan(a) or math.isnan(e):
            return math.isnan(a) and math.isnan(e)
        return abs(a - e) <= max(cfg.abs_tol, cfg.rel_tol * max(abs(a), abs(e)))
    return actual == expected


def _row_tuple(row: dict[str, Any], columns: list[str]) -> tuple:
    return tuple(row.get(column) for column in columns)


def _sort_key(row: tuple) -> tuple:
    return tuple((0, "") if v is None else (1, float(v)) if _is_number(v) else (2, str(v)) for v in row)


def _rows_equal(left: tuple, right: tuple, cfg: JudgeConfig) -> bool:
    return len(left) == len(right) and all(values_equal(a, b, cfg) for a, b in zip(left, right))


def compare_results(
    actual: ExecutionResult,
    expected: ExecutionResult,
    *,
    require_order: bool,
    cfg: JudgeConfig = JudgeConfig(),
) -> Verdict:
    if len(actual.columns) != len(expected.columns):
        return Verdict(False, "column_count_mismatch", f"actual={len(actual.columns)} expected={len(expected.columns)}")
    if actual.truncated and not expected.truncated:
        return Verdict(False, "actual_truncated", f"actual_rows={len(actual.rows)}")
    if len(actual.rows) != len(expected.rows):
        return Verdict(False, "row_count_mismatch", f"actual={len(actual.rows)} expected={len(expected.rows)}")

    actual_rows = [_row_tuple(row, actual.columns) for row in actual.rows]
    expected_rows = [_row_tuple(row, expected.columns) for row in expected.rows]

    if require_order:
        pairs = list(zip(actual_rows, expected_rows))
    else:
        pairs = list(zip(sorted(actual_rows, key=_sort_key), sorted(expected_rows, key=_sort_key)))

    for index, (a_row, e_row) in enumerate(pairs):
        if not _rows_equal(a_row, e_row, cfg):
            return Verdict(False, "value_mismatch", f"row={index} actual={a_row[:4]} expected={e_row[:4]}")
    return Verdict(True)


def compare_rows(
    actual_rows: list[tuple],
    expected_rows: list[tuple],
    *,
    require_order: bool,
    cfg: JudgeConfig = JudgeConfig(),
) -> Verdict:
    """Convenience wrapper for unit tests that already have tuples."""
    if len(actual_rows) != len(expected_rows):
        return Verdict(False, "row_count_mismatch", f"actual={len(actual_rows)} expected={len(expected_rows)}")
    if require_order:
        pairs = list(zip(actual_rows, expected_rows))
    else:
        pairs = list(zip(sorted(actual_rows, key=_sort_key), sorted(expected_rows, key=_sort_key)))
    for index, (a_row, e_row) in enumerate(pairs):
        if not _rows_equal(a_row, e_row, cfg):
            return Verdict(False, "value_mismatch", f"row={index} actual={a_row[:4]} expected={e_row[:4]}")
    return Verdict(True)


__all__ = ["JudgeConfig", "Verdict", "compare_results", "compare_rows", "values_equal"]