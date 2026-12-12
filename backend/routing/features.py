"""Router features for the in-domain demo (Chinese questions, dev_fixture.db).

All features are deterministic and computed from the weak model's own SQL plus its
executed result. No gold SQL/result is ever read here.

The feature set merges three families:
- execution shape (rows/columns/duplicates/NULLs/sortedness vs question intent),
- Chinese intent flags (多少/最高/前N/每个/人均/占比/预算 ...),
- the current deterministic guard signals (coverage gap, top-N gap, empty list,
  per-capita JOIN fanout), so the model can learn when those guards help.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import sqlglot
from sqlglot import exp

from backend.contracts import ExecutionResult

_CHINESE_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                   "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

_INTENTS = (
    ("howmany", r"多少(名|个|位|条|家|种|款)|数量|总数"),
    ("avg", r"平均"),
    ("sum", r"总额|总计|总和|合计"),
    ("max", r"最高|最多|最大|最晚"),
    ("min", r"最低|最少|最小|最早"),
    ("list", r"列出|哪些|每个|各|分别"),
    ("yesno", r"是否|有没有|是不是"),
    ("group", r"每个|各|按(.+?)统计"),
    ("order", r"排序|升序|降序|从高到低|从低到高"),
    ("pct", r"比例|占比|百分比|执行率"),
    ("compare", r"高于|低于|超过|不少于|不低于|大于|小于"),
    ("percapita", r"人均"),
    ("budget", r"预算"),
    ("null", r"为空|未知|记为\s*0|记作\s*0"),
    ("emptyword", r"没有|不含|不存在"),
    ("single", r"是多少|为多少|是多少钱|等于多少"),
    ("topn", r"前\s*([0-9一二三四五六七八九十两]+)|top\s*(\d+)"),
)

_MISMATCH_INTENTS = ("howmany", "avg", "sum", "max", "min")

_METRIC_PATTERN = (
    r"销售总额|销售额|订单总数|订单数|员工人数|人数|平均基本工资|平均工资|"
    r"平均单笔订单金额|预算执行率|预算|执行率|比例|占比|排名|累计销售额|累计订单数"
)


def _topn_value(text: str) -> int:
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    if text in _CHINESE_DIGITS:
        return _CHINESE_DIGITS[text]
    return 0


def _count(tree, node) -> int:
    return len(list(tree.find_all(node))) if tree is not None else 0


def extract_router_features(
    question: str,
    sql: str,
    result: Optional[ExecutionResult],
    expected_groups: Optional[dict[str, int]] = None,
) -> dict[str, float]:
    # Training questions end with an explicit "，返回X和Y" column contract; model
    # features must be computed from the user-style question before that suffix.
    core_question = (question or "").split("，返回")[0].split(",返回")[0]
    q = core_question.lower()
    f: dict[str, float] = {}

    topn_n = 0
    for name, pattern in _INTENTS:
        match = re.search(pattern, q)
        f[f"q_{name}"] = float(bool(match))
        if name == "topn" and match:
            topn_n = _topn_value(match.group(1) or match.group(2) or "")
            f["q_topn_n"] = float(topn_n)

    try:
        tree = sqlglot.parse_one(sql or "", dialect="sqlite")
    except Exception:
        tree = None
    lowered_sql = (sql or "").upper()

    f["sql_joins"] = float(_count(tree, exp.Join))
    f["sql_group_by"] = float(_count(tree, exp.Group))
    f["sql_order_by"] = float(_count(tree, exp.Order))
    f["sql_limit"] = float(tree is not None and tree.args.get("limit") is not None)
    f["sql_distinct"] = float(_count(tree, exp.Distinct))
    f["sql_where"] = float(_count(tree, exp.Where))
    f["sql_aggs"] = float(len(list(tree.find_all(exp.AggFunc)))) if tree is not None else 0.0
    f["sql_subq"] = float(_count(tree, exp.Subquery))
    f["sql_cte"] = float(len(list(tree.find_all(exp.CTE)))) if tree is not None else 0.0
    f["sql_setop"] = float(_count(tree, exp.Union) + _count(tree, exp.Intersect) + _count(tree, exp.Except)) if tree is not None else 0.0
    f["sql_ineq"] = float(_count(tree, exp.GT) + _count(tree, exp.LT) + _count(tree, exp.GTE) + _count(tree, exp.LTE)) if tree is not None else 0.0
    f["sql_star"] = float(tree is not None and any(isinstance(node, exp.Star) for node in tree.find_all(exp.Star)))
    f["sql_tables"] = float(len({table.name.lower() for table in tree.find_all(exp.Table)}) if tree is not None else 0)

    lowered_question = core_question
    metrics = re.findall(_METRIC_PATTERN, lowered_question)
    f["q_metric_count"] = float(len(metrics))
    expected_cols = len(metrics) + (1 if f["q_group"] else 0)
    f["guard_columns_gap"] = float(0)
    has_employees = "EMPLOYEES" in lowered_sql
    has_sales = "SALES_RECORDS" in lowered_sql
    has_departments = "DEPARTMENTS" in lowered_sql
    f["guard_missing_table"] = float(
        ("员工" in lowered_question and not has_employees)
        or ("预算" in lowered_question and "BUDGET" not in lowered_sql)
        or ("季度" in lowered_question and "QUARTER" not in lowered_sql)
        or ("部门" in lowered_question and not has_departments)
    )

    # Deterministic guard signals (deployable counterparts).
    f["guard_fanout"] = float(
        "人均" in q and "EMPLOYEES" in lowered_sql and "SALES_RECORDS" in lowered_sql
    )
    list_words = any(word in core_question for word in ("列出", "哪些", "每个", "各", "前"))
    f["guard_empty_list_intent"] = 0.0
    f["guard_topn_short"] = 0.0
    f["guard_coverage_short"] = 0.0
    f["guard_coverage_ratio"] = 0.0
    if expected_groups:
        for label, needles in (
            ("部门", ("每个部门", "各部门", "所有部门")),
            ("产品线", ("每个产品线", "各产品线", "所有产品线")),
            ("季度", ("每个季度", "各季度", "所有季度")),
        ):
            expected = expected_groups.get(label)
            if expected and any(needle in core_question for needle in needles):
                rows = result.row_count if result is not None else 0
                f["guard_coverage_short"] = float(rows < expected)
                f["guard_coverage_ratio"] = min(2.0, rows / max(1, expected))
                break

    if result is None:
        for key in ("rows", "cols", "trunc", "num_cols", "text_cols", "dup", "const",
                    "null", "sorted", "first_unique", "numeric_frac", "str_frac",
                    "year_frac", "pct_range", "col_q_cov", "val_q_cov"):
            f[f"res_{key}"] = 0.0
        f["res_empty"] = 0.0
        f["res_empty_noncount"] = 0.0
        for name in _MISMATCH_INTENTS:
            f[f"m_{name}"] = 0.0
        for name in ("list", "topn", "yesno", "group", "order", "limit", "compare", "agg",
                     "distinct_dup", "limit_short", "group_agg", "no_group_multi", "single"):
            f[f"m_{name}"] = 0.0
        return f

    f["res_rows"] = float(result.row_count)
    f["res_cols"] = float(len(result.columns))
    f["guard_columns_gap"] = float(len(result.columns) - expected_cols)
    f["res_trunc"] = float(result.truncated)
    types = list(result.column_types.values()) if result.column_types else []
    f["res_num_cols"] = float(sum(t.upper() in {"INTEGER", "REAL", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "BIGINT"} for t in types))
    f["res_text_cols"] = float(sum(t.upper() in {"TEXT", "VARCHAR", "CHAR", "STRING"} for t in types))

    values = [value for row in result.rows for value in row.values()]
    non_null = [value for value in values if value is not None]
    numbers = [float(value) for value in non_null if isinstance(value, (int, float)) and not isinstance(value, bool)]
    f["res_numeric_frac"] = len(numbers) / max(1, len(non_null))
    f["res_str_frac"] = sum(isinstance(value, str) for value in non_null) / max(1, len(non_null))
    f["res_year_frac"] = sum(1900 <= value <= 2100 and float(value).is_integer() for value in numbers) / max(1, len(numbers))
    f["res_pct_range"] = sum(0 <= value <= 100 for value in numbers) / max(1, len(numbers))
    f["res_null"] = 1 - len(non_null) / max(1, len(values))

    signatures = [tuple(row.get(column) for column in result.columns) for row in result.rows]
    f["res_dup"] = 1 - len(set(signatures)) / max(1, len(signatures))
    column_uniques = []
    for column in result.columns:
        seen = [row.get(column) for row in result.rows]
        column_uniques.append(len(set(map(str, seen))) / max(1, len(seen)))
    f["res_const"] = sum(unique <= 1.5 / max(1, len(result.rows)) for unique in column_uniques) / max(1, len(column_uniques))
    f["res_first_unique"] = column_uniques[0] if column_uniques else 0.0

    first = [row.get(result.columns[0]) for row in result.rows]
    f["res_sorted"] = float(all(isinstance(a, (int, float, str)) and a <= b for a, b in zip(first, first[1:]))) if len(first) > 1 else 1.0

    question_tokens = set(re.findall(r"[\u4e00-\u9fff]{2,}", core_question))
    column_tokens = {token for column in result.columns for token in re.findall(r"[a-z_]{3,}", column.lower())}
    f["res_col_q_cov"] = len(question_tokens & column_tokens) / max(1, len(column_tokens))
    string_values = [str(value).lower() for value in non_null if isinstance(value, str)]
    f["res_val_q_cov"] = sum(value in q for value in string_values) / max(1, len(string_values))

    one_numeric = result.row_count == 1 and len(result.columns) == 1 and f["res_num_cols"] >= 1
    for name in _MISMATCH_INTENTS:
        f[f"m_{name}"] = float(f[f"q_{name}"] and not one_numeric)
    f["m_single"] = float(f["q_single"] and not one_numeric)
    f["m_list"] = float(f["q_list"] and result.row_count <= 1 and not f["q_howmany"])
    f["m_topn"] = float(topn_n > 0 and result.row_count < topn_n * 0.5)
    f["m_yesno"] = float(f["q_yesno"] and not (result.row_count <= 1 and len(result.columns) >= 1))
    f["m_group"] = float(f["q_group"] and f["sql_group_by"] == 0)
    f["m_order"] = float(f["q_order"] and f["sql_order_by"] == 0)
    f["m_limit"] = float(f["q_topn"] and f["sql_limit"] == 0)
    f["m_compare"] = float(f["q_compare"] and f["sql_ineq"] == 0 and f["sql_where"] == 0)
    f["m_agg"] = float((f["q_howmany"] or f["q_avg"] or f["q_sum"]) and f["sql_aggs"] == 0)
    f["m_distinct_dup"] = float(f["sql_distinct"] > 0 and f["res_dup"] > 0)
    f["m_limit_short"] = float(f["sql_limit"] > 0 and result.row_count == 0)
    f["m_group_agg"] = float(f["sql_group_by"] > 0 and f["sql_aggs"] == 0)
    f["m_no_group_multi"] = float(
        f["sql_group_by"] == 0 and result.row_count > 1 and not f["q_list"] and f["sql_aggs"] > 0
    )
    f["res_empty"] = float(result.row_count == 0)
    f["res_empty_noncount"] = float(result.row_count == 0 and not (f["q_howmany"] or f["q_yesno"]))
    f["guard_empty_list_intent"] = float(result.row_count == 0 and list_words)
    f["guard_topn_short"] = float(topn_n > 0 and result.row_count < topn_n)
    return f


__all__ = ["extract_router_features"]
