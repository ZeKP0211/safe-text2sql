"""ResultPresenter: normalize execution results and recommend a presentation.

Track C / C20. This module lives in ``backend/stages/`` and therefore only depends
on ``backend.contracts`` plus the standard library: it must never import sibling
stages, concrete adapters, or vendor SDKs (enforced by
``backend/tests/test_architecture.py``).

Public API:
    presenter = ResultPresenter()
    stage_result = presenter.run(context)          # pipeline usage
    presentation = presenter.build_presentation(execution, preferred_chart)
"""

from __future__ import annotations

import re
from typing import Any, Optional

from backend.contracts import (
    BaseStage,
    ChartConfig,
    ChartType,
    ErrorCode,
    ExecutionResult,
    PresentationResult,
    QueryContext,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)

_NUMERIC_TYPE_NAMES = frozenset(
    {
        "INTEGER",
        "BIGINT",
        "SMALLINT",
        "TINYINT",
        "REAL",
        "FLOAT",
        "DOUBLE",
        "DECIMAL",
        "NUMERIC",
    }
)

_TIME_COLUMN_HINTS = ("date", "time", "month", "quarter", "year", "day")

_TIME_VALUE_PATTERNS = (
    re.compile(r"^\d{4}-Q[1-4]$", re.IGNORECASE),
    re.compile(r"^\d{4}-\d{2}(-\d{2})?$"),
    re.compile(r"^\d{4}-\d{2}-\d{2}T"),
)

# Beyond this many categories a chart becomes unreadable; fall back to the table.
_MAX_CATEGORIES = 12

_CHART_REASONS = {
    ChartType.BAR: "1 个分类维度 + 1 个数值列，推荐柱状图对比。",
    ChartType.LINE: "分类维度呈时间顺序，推荐折线图展示趋势。",
    ChartType.PIE: "1 个分类维度 + 1 个数值列，推荐饼图展示占比。",
}


class ResultPresenter(BaseStage):
    """Final pipeline stage: turn an ``ExecutionResult`` into a ``PresentationResult``."""

    @property
    def name(self) -> StageName:
        return StageName.RESULT_PRESENTER

    def run(self, context: QueryContext) -> StageResult:
        execution = context.execution_result
        if execution is None:
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="missing execution result",
                error=StructuredError(
                    code=ErrorCode.INTERNAL_ERROR,
                    message="结果呈现失败：缺少查询执行结果。",
                    stage=self.name.value,
                    details={"reason": "execution_result is None"},
                ),
            )

        presentation = self.build_presentation(
            execution, context.request.preferred_chart
        )
        context.presentation = presentation
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=f"Recommended presentation: {presentation.recommended_chart.value}",
            metadata={
                "row_count": presentation.row_count,
                "truncated": presentation.truncated,
            },
        )

    # ------------------------------------------------------------------
    # Presentation building
    # ------------------------------------------------------------------

    def build_presentation(
        self,
        execution: ExecutionResult,
        preferred_chart: Optional[ChartType] = None,
    ) -> PresentationResult:
        """Normalize rows/columns and attach a chart recommendation + ECharts option."""
        columns = list(execution.columns)
        rows = [self._normalize_row(row, columns) for row in execution.rows]
        column_types = {name: execution.column_types.get(name, "") for name in columns}
        numeric_columns = [
            name for name in columns if self._is_numeric_column(name, column_types, rows)
        ]
        category_columns = [name for name in columns if name not in numeric_columns]

        chart_type = self._recommend_chart(
            rows=rows,
            numeric_columns=numeric_columns,
            category_columns=category_columns,
            preferred_chart=preferred_chart,
        )
        chart_config = self._build_chart_config(
            chart_type=chart_type,
            rows=rows,
            numeric_columns=numeric_columns,
            category_columns=category_columns,
            preferred_chart=preferred_chart,
        )

        return PresentationResult(
            columns=columns,
            column_types=column_types,
            rows=rows,
            row_count=len(rows),
            truncated=execution.truncated,
            recommended_chart=chart_type,
            chart_config=chart_config,
        )

    # ------------------------------------------------------------------
    # Recommendations
    # ------------------------------------------------------------------

    def _recommend_chart(
        self,
        *,
        rows: list[dict[str, Any]],
        numeric_columns: list[str],
        category_columns: list[str],
        preferred_chart: Optional[ChartType],
    ) -> ChartType:
        if not rows or not numeric_columns:
            return ChartType.TABLE

        chartable = self._is_chartable(rows, numeric_columns, category_columns)

        if preferred_chart is not None:
            if preferred_chart is ChartType.TABLE:
                return ChartType.TABLE
            if chartable:
                return preferred_chart

        if not chartable:
            return ChartType.TABLE

        if self._is_time_like(category_columns[0], rows):
            return ChartType.LINE
        return ChartType.BAR

    @staticmethod
    def _is_chartable(
        rows: list[dict[str, Any]],
        numeric_columns: list[str],
        category_columns: list[str],
    ) -> bool:
        if len(numeric_columns) != 1 or len(category_columns) != 1:
            return False
        category_count = len(
            {str(row.get(category_columns[0])) for row in rows if row.get(category_columns[0]) is not None}
        )
        return 1 <= category_count <= _MAX_CATEGORIES

    def _is_numeric_column(
        self, column: str, column_types: dict[str, str], rows: list[dict[str, Any]]
    ) -> bool:
        declared = column_types.get(column, "").strip().upper()
        if declared in _NUMERIC_TYPE_NAMES:
            return True

        values = [row.get(column) for row in rows if row.get(column) is not None]
        if not values:
            return False
        return all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values)

    def _is_time_like(self, column: str, rows: list[dict[str, Any]]) -> bool:
        lowered = column.lower()
        if any(hint in lowered for hint in _TIME_COLUMN_HINTS):
            return True

        values = [row.get(column) for row in rows if row.get(column) is not None]
        if not values:
            return False
        return all(
            isinstance(value, str)
            and any(pattern.match(value) for pattern in _TIME_VALUE_PATTERNS)
            for value in values
        )

    # ------------------------------------------------------------------
    # Chart config
    # ------------------------------------------------------------------

    def _build_chart_config(
        self,
        *,
        chart_type: ChartType,
        rows: list[dict[str, Any]],
        numeric_columns: list[str],
        category_columns: list[str],
        preferred_chart: Optional[ChartType],
    ) -> ChartConfig:
        if chart_type is ChartType.TABLE:
            reason = "当前结果更适合表格展示。"
            if preferred_chart is not None and preferred_chart is not ChartType.TABLE:
                reason = "数据形状不支持所选图表类型，已回退为表格。"
            return ChartConfig(
                chart_type=ChartType.TABLE,
                title="查询结果",
                echarts_option=None,
                reason=reason,
            )

        category_column = category_columns[0]
        value_column = numeric_columns[0]
        categories = [str(row.get(category_column)) for row in rows]
        values = [row.get(value_column) for row in rows]
        title = f"{value_column} 按 {category_column} 分布"

        option: dict[str, Any] = {
            "title": {"text": title},
            "tooltip": {"trigger": "axis"},
            "xAxis": {"type": "category", "data": categories},
            "yAxis": {"type": "value", "name": value_column},
            "series": [{"name": value_column, "type": "bar", "data": values}],
        }

        if chart_type is ChartType.LINE:
            option["series"][0]["type"] = "line"
            option["series"][0]["smooth"] = True
        elif chart_type is ChartType.PIE:
            option = {
                "title": {"text": title},
                "tooltip": {"trigger": "item"},
                "series": [
                    {
                        "name": value_column,
                        "type": "pie",
                        "radius": "60%",
                        "data": [
                            {"name": category, "value": value}
                            for category, value in zip(categories, values)
                        ],
                    }
                ],
            }

        return ChartConfig(
            chart_type=chart_type,
            title=title,
            echarts_option=option,
            reason=_CHART_REASONS[chart_type],
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_row(row: dict[str, Any], columns: list[str]) -> dict[str, Any]:
        """Keep only known columns; fill missing keys with None (rendered as NULL)."""
        return {column: row.get(column) for column in columns}
