"""Deterministic SQL/result shape verifier features (B-track).

Weak-model errors on BIRD are mostly semantic: the SQL validates and executes, but the
result has the wrong shape or violates an intent in the question (e.g. "how many" returns
many rows, "top 5" returns 2 rows, a listed entity comes back numeric). These features
turn that observation into a cheap correctness signal without another model call.

`extract_shape_features` is pure: it only reads the question, the candidate SQL and the
already-executed `ExecutionResult`. It never sees the gold SQL or gold result.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import sqlglot
from sqlglot import exp

from backend.contracts import ExecutionResult

_INTENTS = (
    ("howmany", r"\bhow many\b|\bnumber of\b"),
    ("avg", r"\baverage\b|\bmean\b"),
    ("sum", r"\btotal\b|\bsum\b|\bcombined\b"),
    ("max", r"\bhighest\b|\bmaximum\b|\bmost\b|\blargest\b|\btop\b"),
    ("min", r"\blowest\b|\bminimum\b|\bleast\b|\bsmallest\b|\bbottom\b"),
    ("list", r"\blist\b|\bwhat are\b|\bwhich\b|\bgive me\b|\bfind\b|\bname\b|\bnames\b"),
    ("topn", r"\btop\s*(\d+)\b|\bfirst\s*(\d+)\b"),
    ("yesno", r"\bis there\b|\bare there\b|\bdoes\b|\bdo any\b|\bwhether\b"),
    ("year", r"\byear\b"),
    ("pct", r"\bpercentage\b|\bpercent\b|\bratio\b|\bproportion\b|\brate\b"),
    ("compare", r"\bmore than\b|\bless than\b|\bgreater\b|\bhigher than\b|\blower than\b|\bat least\b|\babove\b|\bbelow\b"),
    ("setop", r"\bboth\b|\beither\b|\bexcept\b|\bnot in\b|\bunion\b"),
    ("group", r"\bper\b|\beach\b|\bfor each\b"),
    ("order", r"\bhighest\b|\blowest\b|\btop\b|\bmost\b|\brank\b|\border\b"),
)

_EMPTY_KEYS = (
    "res_rows", "res_cols", "res_trunc", "res_num_cols", "res_text_cols", "res_dup",
    "res_const", "res_null", "res_sorted", "res_first_unique", "res_numeric_frac",
    "res_str_frac", "res_year_frac", "res_pct_range", "res_col_q_cov", "res_val_q_cov",
)

_MISMATCH_KEYS = (
    "howmany", "avg", "sum", "max", "min", "list", "topn", "yesno", "year", "pct",
    "group", "order", "limit", "compare", "setop", "agg", "distinct_dup", "limit_short",
    "group_agg", "no_group_multi",
)


def _count(tree, node) -> int:
    return len(list(tree.find_all(node))) if tree is not None else 0


def extract_shape_features(
    question: str,
    sql: str,
    result: Optional[ExecutionResult],
) -> dict[str, float]:
    """Return `shape_*` features; all values are numeric for tree models."""
    q = (question or "").lower()
    f: dict[str, float] = {}

    for name, pattern in _INTENTS:
        match = re.search(pattern, q)
        f[f"shape_q_{name}"] = float(bool(match))
        if name == "topn":
            f["shape_q_topn_n"] = float(match.group(1) or match.group(2)) if match else 0.0

    try:
        tree = sqlglot.parse_one(sql or "", dialect="sqlite")
    except Exception:
        tree = None

    f["shape_sql_joins"] = float(_count(tree, exp.Join))
    f["shape_sql_group_by"] = float(_count(tree, exp.Group))
    f["shape_sql_order_by"] = float(_count(tree, exp.Order))
    f["shape_sql_limit"] = 1.0 if tree is not None and tree.args.get("limit") is not None else 0.0
    f["shape_sql_distinct"] = float(_count(tree, exp.Distinct))
    f["shape_sql_where"] = float(_count(tree, exp.Where))
    f["shape_sql_aggs"] = float(len(list(tree.find_all(exp.AggFunc)))) if tree is not None else 0.0
    f["shape_sql_subq"] = float(_count(tree, exp.Subquery))
    f["shape_sql_cte"] = float(len(list(tree.find_all(exp.CTE)))) if tree is not None else 0.0
    f["shape_sql_setop"] = float(_count(tree, exp.Union) + _count(tree, exp.Intersect) + _count(tree, exp.Except)) if tree is not None else 0.0
    f["shape_sql_ineq"] = float(_count(tree, exp.GT) + _count(tree, exp.LT) + _count(tree, exp.GTE) + _count(tree, exp.LTE)) if tree is not None else 0.0
    f["shape_sql_star"] = float(1 if tree is not None and any(isinstance(x, exp.Star) for x in tree.find_all(exp.Star)) else 0)

    if result is None:
        for key in _EMPTY_KEYS:
            f[f"shape_{key}"] = 0.0
        for key in _MISMATCH_KEYS:
            f[f"shape_m_{key}"] = 0.0
        f["shape_empty"] = 0.0
        f["shape_empty_noncount"] = 0.0
        return f

    f["shape_res_rows"] = result.row_count
    f["shape_res_cols"] = len(result.columns)
    f["shape_res_trunc"] = float(result.truncated)
    types = list(result.column_types.values())
    f["shape_res_num_cols"] = sum(
        t.upper() in {"INTEGER", "REAL", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "BIGINT"} for t in types
    )
    f["shape_res_text_cols"] = sum(t.upper() in {"TEXT", "VARCHAR", "CHAR", "STRING"} for t in types)

    values = [value for row in result.rows for value in row.values()]
    non_null = [value for value in values if value is not None]
    numbers = [float(value) for value in non_null if isinstance(value, (int, float)) and not isinstance(value, bool)]
    f["shape_res_numeric_frac"] = len(numbers) / max(1, len(non_null))
    f["shape_res_str_frac"] = sum(isinstance(value, str) for value in non_null) / max(1, len(non_null))
    f["shape_res_year_frac"] = sum(1900 <= value <= 2100 and float(value).is_integer() for value in numbers) / max(1, len(numbers))
    f["shape_res_pct_range"] = sum(0 <= value <= 100 for value in numbers) / max(1, len(numbers))
    f["shape_res_null"] = 1 - len(non_null) / max(1, len(values))

    signatures = [tuple(row.get(column) for column in result.columns) for row in result.rows]
    f["shape_res_dup"] = 1 - len(set(signatures)) / max(1, len(signatures))
    column_uniques = []
    for column in result.columns:
        seen = [row.get(column) for row in result.rows]
        column_uniques.append(len(set(map(str, seen))) / max(1, len(seen)))
    f["shape_res_const"] = sum(u <= 1.5 / max(1, len(result.rows)) for u in column_uniques) / max(1, len(column_uniques))
    f["shape_res_first_unique"] = column_uniques[0] if column_uniques else 0.0

    first = [row.get(result.columns[0]) for row in result.rows]
    f["shape_res_sorted"] = float(
        all(isinstance(a, (int, float, str)) and a <= b for a, b in zip(first, first[1:]))
    ) if len(first) > 1 else 1.0

    question_tokens = set(re.findall(r"[a-z_]{3,}", q))
    column_tokens = {t for column in result.columns for t in re.findall(r"[a-z_]{3,}", column.lower())}
    f["shape_res_col_q_cov"] = len(question_tokens & column_tokens) / max(1, len(column_tokens))
    string_values = [str(value).lower() for value in non_null if isinstance(value, str)]
    f["shape_res_val_q_cov"] = sum(value in q for value in string_values) / max(1, len(string_values))

    one_numeric = result.row_count == 1 and len(result.columns) == 1 and f["shape_res_num_cols"] >= 1
    for name in ("howmany", "avg", "sum", "max", "min"):
        f[f"shape_m_{name}"] = float(f[f"shape_q_{name}"] and not one_numeric)
    f["shape_m_list"] = float(f["shape_q_list"] and result.row_count <= 1 and not f["shape_q_howmany"])
    f["shape_m_topn"] = float(
        f["shape_q_topn"] and f["shape_q_topn_n"] > 0 and result.row_count < f["shape_q_topn_n"] * 0.5
    )
    f["shape_m_yesno"] = float(f["shape_q_yesno"] and not (result.row_count <= 1 and len(result.columns) >= 1))
    f["shape_m_year"] = float(f["shape_q_year"] and f["shape_res_year_frac"] < 0.5 and f["shape_res_numeric_frac"] > 0)
    f["shape_m_pct"] = float(f["shape_q_pct"] and f["shape_res_numeric_frac"] > 0 and f["shape_res_pct_range"] < 0.9)
    f["shape_m_group"] = float(f["shape_q_group"] and f["shape_sql_group_by"] == 0)
    f["shape_m_order"] = float(f["shape_q_order"] and f["shape_sql_order_by"] == 0)
    f["shape_m_limit"] = float(f["shape_q_topn"] and f["shape_sql_limit"] == 0)
    f["shape_m_compare"] = float(f["shape_q_compare"] and f["shape_sql_ineq"] == 0 and f["shape_sql_where"] == 0)
    f["shape_m_setop"] = float(f["shape_q_setop"] and f["shape_sql_setop"] == 0)
    f["shape_m_agg"] = float((f["shape_q_howmany"] or f["shape_q_avg"] or f["shape_q_sum"]) and f["shape_sql_aggs"] == 0)
    f["shape_m_distinct_dup"] = float(f["shape_sql_distinct"] > 0 and f["shape_res_dup"] > 0)
    f["shape_m_limit_short"] = float(f["shape_sql_limit"] > 0 and result.row_count == 0)
    f["shape_m_group_agg"] = float(f["shape_sql_group_by"] > 0 and f["shape_sql_aggs"] == 0)
    f["shape_m_no_group_multi"] = float(
        f["shape_sql_group_by"] == 0 and result.row_count > 1 and not f["shape_q_list"] and f["shape_sql_aggs"] > 0
    )
    f["shape_empty"] = float(result.row_count == 0)
    f["shape_empty_noncount"] = float(result.row_count == 0 and not (f["shape_q_howmany"] or f["shape_q_yesno"]))
    return f


__all__ = ["extract_shape_features"]