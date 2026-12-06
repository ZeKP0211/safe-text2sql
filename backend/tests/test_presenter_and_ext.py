"""Unit tests for ResultPresenter (C20).

Pure in-memory construction of ``ExecutionResult``: no database, no LLM.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.contracts import (
    ChartType,
    ErrorCode,
    ExecutionResult,
    QueryContext,
    QueryRequest,
    StageName,
    StageStatus,
)
from backend.stages.presenter import ResultPresenter


def _execution(
    columns: list[str],
    rows: list[dict[str, Any]],
    column_types: Optional[dict[str, str]] = None,
    truncated: bool = False,
) -> ExecutionResult:
    return ExecutionResult(
        columns=columns,
        column_types=column_types or {},
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
    )


def _context(
    execution: ExecutionResult, preferred_chart: Optional[ChartType] = None
) -> QueryContext:
    return QueryContext(
        request=QueryRequest(question="测试问题", preferred_chart=preferred_chart),
        execution_result=execution,
    )


def _department_sales() -> ExecutionResult:
    return _execution(
        ["department", "total_sales"],
        [
            {"department": "研发部", "total_sales": 800000.0},
            {"department": "销售部", "total_sales": 3210000.0},
            {"department": "市场部", "total_sales": 710000.0},
        ],
        {"department": "TEXT", "total_sales": "REAL"},
    )


def test_recommends_bar_for_category_and_metric() -> None:
    presentation = ResultPresenter().build_presentation(_department_sales())

    assert presentation.recommended_chart is ChartType.BAR
    assert presentation.chart_config is not None
    assert presentation.chart_config.chart_type is ChartType.BAR
    option = presentation.chart_config.echarts_option
    assert option is not None
    assert option["xAxis"]["data"] == ["研发部", "销售部", "市场部"]
    assert option["series"][0]["type"] == "bar"


def test_recommends_line_for_time_named_column() -> None:
    execution = _execution(
        ["quarter", "total_sales"],
        [
            {"quarter": "2025-Q1", "total_sales": 910000.0},
            {"quarter": "2025-Q2", "total_sales": 1110000.0},
            {"quarter": "2025-Q3", "total_sales": 1610000.0},
        ],
        {"quarter": "TEXT", "total_sales": "REAL"},
    )

    presentation = ResultPresenter().build_presentation(execution)

    assert presentation.recommended_chart is ChartType.LINE
    assert presentation.chart_config.echarts_option["series"][0]["type"] == "line"
    assert presentation.chart_config.echarts_option["series"][0]["smooth"] is True


def test_recommends_line_for_time_like_values() -> None:
    execution = _execution(
        ["period", "amount"],
        [
            {"period": "2025-Q1", "amount": 1},
            {"period": "2025-Q2", "amount": 2},
        ],
        {"period": "TEXT", "amount": "INTEGER"},
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.LINE


def test_preferred_pie_is_honoured_when_compatible() -> None:
    presentation = ResultPresenter().build_presentation(
        _department_sales(), ChartType.PIE
    )

    assert presentation.recommended_chart is ChartType.PIE
    option = presentation.chart_config.echarts_option
    assert option is not None
    assert option["series"][0]["type"] == "pie"
    assert option["series"][0]["data"][0] == {"name": "研发部", "value": 800000.0}


def test_preferred_table_overrides_chart_recommendation() -> None:
    presentation = ResultPresenter().build_presentation(
        _department_sales(), ChartType.TABLE
    )

    assert presentation.recommended_chart is ChartType.TABLE
    assert presentation.chart_config.echarts_option is None


def test_preferred_chart_falls_back_when_data_is_not_chartable() -> None:
    execution = _execution(
        ["name", "title"],
        [{"name": "张三", "title": "架构师"}, {"name": "李四", "title": "工程师"}],
        {"name": "TEXT", "title": "TEXT"},
    )

    presentation = ResultPresenter().build_presentation(execution, ChartType.BAR)

    assert presentation.recommended_chart is ChartType.TABLE
    assert "回退" in presentation.chart_config.reason


def test_empty_result_falls_back_to_table() -> None:
    presentation = ResultPresenter().build_presentation(_execution(["a"], []))

    assert presentation.recommended_chart is ChartType.TABLE
    assert presentation.chart_config.echarts_option is None
    assert presentation.row_count == 0


def test_text_only_result_falls_back_to_table() -> None:
    execution = _execution(
        ["name", "title"],
        [{"name": "张三", "title": "架构师"}],
        {"name": "TEXT", "title": "TEXT"},
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.TABLE


def test_single_row_with_category_recommends_bar() -> None:
    execution = _execution(
        ["department", "total_sales"],
        [{"department": "研发部", "total_sales": 800000.0}],
        {"department": "TEXT", "total_sales": "REAL"},
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.BAR


def test_numeric_only_result_falls_back_to_table() -> None:
    execution = _execution(
        ["total_sales"],
        [{"total_sales": 100.0}, {"total_sales": 200.0}],
        {"total_sales": "REAL"},
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.TABLE


def test_too_many_categories_falls_back_to_table() -> None:
    rows = [{"category": f"c{index}", "value": index} for index in range(13)]
    execution = _execution(
        ["category", "value"], rows, {"category": "TEXT", "value": "INTEGER"}
    )

    presentation = ResultPresenter().build_presentation(execution)

    assert presentation.recommended_chart is ChartType.TABLE
    assert presentation.chart_config.echarts_option is None


def test_multiple_numeric_columns_fall_back_to_table() -> None:
    execution = _execution(
        ["department", "total_sales", "headcount"],
        [{"department": "研发部", "total_sales": 1.0, "headcount": 10}],
        {"department": "TEXT", "total_sales": "REAL", "headcount": "INTEGER"},
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.TABLE


def test_numeric_column_without_declared_type_is_detected_from_values() -> None:
    execution = _execution(
        ["department", "total_sales"],
        [{"department": "研发部", "total_sales": 1.0}, {"department": "销售部", "total_sales": 2.0}],
    )

    assert ResultPresenter().build_presentation(execution).recommended_chart is ChartType.BAR


def test_truncated_flag_is_preserved() -> None:
    execution = _execution(
        ["department", "total_sales"],
        [{"department": "研发部", "total_sales": 1.0}],
        {"department": "TEXT", "total_sales": "REAL"},
        truncated=True,
    )

    assert ResultPresenter().build_presentation(execution).truncated is True


def test_rows_are_trimmed_and_missing_columns_filled_with_none() -> None:
    execution = _execution(
        ["name", "note"],
        [{"name": "张三", "unexpected": "x"}],
        {"name": "TEXT", "note": "TEXT"},
    )

    presentation = ResultPresenter().build_presentation(execution)

    assert presentation.rows == [{"name": "张三", "note": None}]


def test_run_sets_presentation_and_reports_recommendation() -> None:
    presenter = ResultPresenter()
    context = _context(_department_sales())

    stage_result = presenter.run(context)

    assert stage_result.stage is StageName.RESULT_PRESENTER
    assert stage_result.status is StageStatus.SUCCESS
    assert "bar" in stage_result.output_summary
    assert context.presentation is not None
    assert context.presentation.recommended_chart is ChartType.BAR


def test_run_without_execution_result_returns_failed_stage() -> None:
    context = QueryContext(request=QueryRequest(question="测试问题"))

    stage_result = ResultPresenter().run(context)

    assert stage_result.status is StageStatus.FAILED
    assert stage_result.error is not None
    assert stage_result.error.code is ErrorCode.INTERNAL_ERROR
    assert context.presentation is None
