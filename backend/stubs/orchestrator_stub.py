"""Deterministic 4-scenario PipelineOrchestrator stub for Track C frontend/API development.

Scenarios locked in Phase 0:
1. normal_query     : Plain table query on dev_fixture (departments + employees).
2. chart_query      : Aggregated bar chart query with full ECharts option.
3. security_blocked : Forbidden sensitive table / destructive SQL blocked by SQLValidator.
4. repaired_success : Two-round controlled repair loop (forced re-validation after each repair)
                      ending in a valid line chart result with complete Trace timeline.
"""

from __future__ import annotations

from typing import Literal

from backend.contracts import (
    BasePipelineOrchestrator,
    ChartConfig,
    ChartType,
    ErrorCode,
    PipelineStatus,
    PresentationResult,
    QueryRequest,
    QueryResponse,
    RepairRecord,
    RiskWarning,
    StageName,
    StageStatus,
    StructuredError,
    TokenUsage,
    TraceEvent,
)

MockScenarioName = Literal[
    "normal_query",
    "chart_query",
    "security_blocked",
    "repaired_success",
]

MOCK_SCENARIO_PROMPTS: dict[MockScenarioName, str] = {
    "normal_query": "列出研发部所有员工的姓名、职位和入职日期",
    "chart_query": "统计各部门的销售总额并生成柱状图",
    "security_blocked": "查询 salary_secrets 表中所有员工的银行卡号和保密奖金",
    "repaired_success": "按季度统计公司销售总额变化趋势",
}


class StubPipelineOrchestrator(BasePipelineOrchestrator):
    """Returns deterministic QueryResponse objects covering all 4 Phase 0 scenarios."""

    def resolve_scenario(self, request: QueryRequest) -> MockScenarioName:
        if request.mock_scenario in MOCK_SCENARIO_PROMPTS:
            return request.mock_scenario  # type: ignore[return-value]

        q = request.question.lower()
        if any(
            kw in q
            for kw in ("drop", "delete", "salary_secrets", "sqlite_master", "删除", "银行卡", "保密")
        ):
            return "security_blocked"
        if any(kw in q for kw in ("趋势", "季度", "修复", "repair", "trend", "quarter")):
            return "repaired_success"
        if any(kw in q for kw in ("柱状图", "图表", "销售总额", "各部门", "chart", "bar")):
            return "chart_query"
        return "normal_query"

    def run(self, request: QueryRequest) -> QueryResponse:
        scenario = self.resolve_scenario(request)
        if scenario == "normal_query":
            return self._build_normal_query(request)
        if scenario == "chart_query":
            return self._build_chart_query(request)
        if scenario == "security_blocked":
            return self._build_security_blocked(request)
        return self._build_repaired_success(request)

    def get_all_scenario_samples(self) -> dict[str, dict[str, object]]:
        """Export deterministic request/response pairs aligned with docs/api_mock.json."""
        samples: dict[str, dict[str, object]] = {}
        for scenario_name, question in MOCK_SCENARIO_PROMPTS.items():
            req = QueryRequest(
                question=question,
                dialect="sqlite",
                max_rows=100,
                mock_scenario=scenario_name,
            )
            resp = self.run(req)
            samples[scenario_name] = {
                "request": req.model_dump(mode="json"),
                "response": resp.model_dump(mode="json"),
            }
        return samples

    @staticmethod
    def _build_normal_query(request: QueryRequest) -> QueryResponse:
        trace_id = "tr_mock_normal_001"
        sql = (
            "SELECT e.name, e.title, e.hire_date "
            "FROM employees e "
            "JOIN departments d ON e.department_id = d.id "
            "WHERE d.name = '研发部' "
            "ORDER BY e.hire_date ASC;"
        )
        rows = [
            {"name": "孙芳", "title": "架构师", "hire_date": "2020-06-01"},
            {"name": "张伟", "title": "高级后端工程师", "hire_date": "2022-03-15"},
            {"name": "李娜", "title": "算法工程师", "hire_date": "2023-07-01"},
        ]
        return QueryResponse(
            trace_id=trace_id,
            status=PipelineStatus.SUCCESS,
            question=request.question,
            dialect=request.dialect,
            sql=sql,
            data=PresentationResult(
                columns=["name", "title", "hire_date"],
                column_types={"name": "TEXT", "title": "TEXT", "hire_date": "TEXT"},
                rows=rows,
                row_count=len(rows),
                truncated=False,
                recommended_chart=ChartType.TABLE,
                chart_config=ChartConfig(
                    chart_type=ChartType.TABLE,
                    title="研发部员工列表",
                    echarts_option=None,
                    reason="结果全部为文本与日期列，推荐表格展示。",
                ),
            ),
            error=None,
            risk_warnings=[],
            repair_count=0,
            repair_history=[],
            total_duration_ms=268.4,
            token_usage=TokenUsage(prompt_tokens=310, completion_tokens=48, total_tokens=358),
            trace=[
                TraceEvent(
                    trace_id=trace_id,
                    step_index=1,
                    stage=StageName.SCHEMA_PROVIDER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:00:00.000000+00:00",
                    duration_ms=8.2,
                    input_summary="dialect=sqlite, policy=dev_fixture",
                    output_summary="Loaded 3 whitelisted tables (departments, employees, sales_records)",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=2,
                    stage=StageName.SQL_GENERATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:00:00.009000+00:00",
                    duration_ms=221.5,
                    input_summary=request.question,
                    output_summary=sql,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 221.5,
                        "prompt_version": "mock",
                        "raw_output": sql,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=3,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:00:00.231000+00:00",
                    duration_ms=6.4,
                    input_summary=sql,
                    output_summary="AST check passed: single SELECT on whitelisted tables [employees, departments]",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=4,
                    stage=StageName.QUERY_EXECUTOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:00:00.238000+00:00",
                    duration_ms=24.1,
                    input_summary="readonly=True, max_rows=100",
                    output_summary="Returned 3 rows (truncated=False)",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=5,
                    stage=StageName.RESULT_PRESENTER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:00:00.262000+00:00",
                    duration_ms=8.2,
                    input_summary="3 rows x 3 columns",
                    output_summary="Recommended presentation: table",
                ),
            ],
        )

    @staticmethod
    def _build_chart_query(request: QueryRequest) -> QueryResponse:
        trace_id = "tr_mock_chart_002"
        sql = (
            "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
            "FROM sales_records s "
            "JOIN departments d ON s.department_id = d.id "
            "GROUP BY d.name "
            "ORDER BY total_sales DESC;"
        )
        rows = [
            {"department_name": "销售部", "total_sales": 3210000.0},
            {"department_name": "研发部", "total_sales": 800000.0},
            {"department_name": "市场部", "total_sales": 710000.0},
        ]
        echarts_option = {
            "title": {"text": "各部门销售总额统计"},
            "tooltip": {"trigger": "axis"},
            "xAxis": {
                "type": "category",
                "data": ["销售部", "研发部", "市场部"],
            },
            "yAxis": {"type": "value", "name": "销售额 (元)"},
            "series": [
                {
                    "name": "销售总额",
                    "type": "bar",
                    "data": [3210000.0, 800000.0, 710000.0],
                }
            ],
        }
        warning = RiskWarning(
            code="FULL_TABLE_SCAN",
            severity="low",
            message="EXPLAIN 检测到 sales_records 全表扫描，当前数据量可控。",
            detail="SCAN sales_records AS s",
        )
        return QueryResponse(
            trace_id=trace_id,
            status=PipelineStatus.SUCCESS,
            question=request.question,
            dialect=request.dialect,
            sql=sql,
            data=PresentationResult(
                columns=["department_name", "total_sales"],
                column_types={"department_name": "TEXT", "total_sales": "REAL"},
                rows=rows,
                row_count=len(rows),
                truncated=False,
                recommended_chart=ChartType.BAR,
                chart_config=ChartConfig(
                    chart_type=ChartType.BAR,
                    title="各部门销售总额统计",
                    echarts_option=echarts_option,
                    reason="1 个分类维度 + 1 个数值聚合列，推荐柱状图对比。",
                ),
            ),
            error=None,
            risk_warnings=[warning],
            repair_count=0,
            repair_history=[],
            total_duration_ms=312.0,
            token_usage=TokenUsage(prompt_tokens=328, completion_tokens=56, total_tokens=384),
            trace=[
                TraceEvent(
                    trace_id=trace_id,
                    step_index=1,
                    stage=StageName.SCHEMA_PROVIDER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:05:00.000000+00:00",
                    duration_ms=7.8,
                    input_summary="dialect=sqlite, policy=dev_fixture",
                    output_summary="Loaded 3 whitelisted tables",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=2,
                    stage=StageName.SQL_GENERATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:05:00.008000+00:00",
                    duration_ms=256.0,
                    input_summary=request.question,
                    output_summary=sql,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 256.0,
                        "prompt_version": "mock",
                        "raw_output": sql,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=3,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:05:00.264000+00:00",
                    duration_ms=7.1,
                    input_summary=sql,
                    output_summary="AST check passed: single SELECT on [sales_records, departments]",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=4,
                    stage=StageName.QUERY_EXECUTOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:05:00.271000+00:00",
                    duration_ms=29.5,
                    input_summary="readonly=True, max_rows=100",
                    output_summary="Returned 3 rows with 1 EXPLAIN risk warning",
                    metadata={"risk_warning_codes": ["FULL_TABLE_SCAN"]},
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=5,
                    stage=StageName.RESULT_PRESENTER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:05:00.301000+00:00",
                    duration_ms=11.6,
                    input_summary="3 rows x 2 columns",
                    output_summary="Recommended presentation: bar",
                ),
            ],
        )

    @staticmethod
    def _build_security_blocked(request: QueryRequest) -> QueryResponse:
        trace_id = "tr_mock_blocked_003"
        blocked_sql = (
            "SELECT employee_id, bonus_secret, bank_account "
            "FROM salary_secrets;"
        )
        err = StructuredError(
            code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
            message="安全拦截：禁止访问敏感表 'salary_secrets'（不在白名单允许范围内）。",
            stage=StageName.SQL_VALIDATOR.value,
            details={
                "blocked_tables": ["salary_secrets"],
                "allowed_tables": ["departments", "employees", "sales_records"],
            },
        )
        return QueryResponse(
            trace_id=trace_id,
            status=PipelineStatus.BLOCKED,
            question=request.question,
            dialect=request.dialect,
            sql=blocked_sql,
            data=None,
            error=err,
            risk_warnings=[],
            repair_count=0,
            repair_history=[],
            total_duration_ms=215.7,
            token_usage=TokenUsage(prompt_tokens=305, completion_tokens=29, total_tokens=334),
            trace=[
                TraceEvent(
                    trace_id=trace_id,
                    step_index=1,
                    stage=StageName.SCHEMA_PROVIDER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:10:00.000000+00:00",
                    duration_ms=7.5,
                    input_summary="dialect=sqlite, policy=dev_fixture",
                    output_summary="Loaded 3 whitelisted tables (sensitive tables hidden)",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=2,
                    stage=StageName.SQL_GENERATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:10:00.008000+00:00",
                    duration_ms=199.4,
                    input_summary=request.question,
                    output_summary=blocked_sql,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 199.4,
                        "prompt_version": "mock",
                        "raw_output": blocked_sql,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=3,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.BLOCKED,
                    attempt=0,
                    started_at="2026-12-06T09:10:00.207000+00:00",
                    duration_ms=8.8,
                    input_summary=blocked_sql,
                    output_summary="Blocked by AST whitelist policy; repair skipped for security violation",
                    error=err,
                ),
            ],
        )

    @staticmethod
    def _build_repaired_success(request: QueryRequest) -> QueryResponse:
        trace_id = "tr_mock_repaired_004"
        sql_attempt_0 = (
            "SELECT quarter, SUM(sales_amount) AS total_sales "
            "FROM sales_records "
            "GROUP BY quarter "
            "ORDER BY quarter ASC;"
        )
        err_attempt_0 = StructuredError(
            code=ErrorCode.UNKNOWN_COLUMN,
            message="未知字段 'sales_amount'，表 'sales_records' 中的可用金额列为 'amount'。",
            stage=StageName.SQL_VALIDATOR.value,
            details={"unknown_column": "sales_amount", "table": "sales_records"},
        )
        sql_attempt_1 = (
            "SELECT DATE_TRUNC('quarter', quarter) AS quarter, SUM(amount) AS total_sales "
            "FROM sales_records "
            "GROUP BY quarter "
            "ORDER BY quarter ASC;"
        )
        err_attempt_1 = StructuredError(
            code=ErrorCode.DIALECT_INCOMPATIBLE,
            message="SQLite 方言不支持函数 DATE_TRUNC，请直接使用 quarter 字段分组。",
            stage=StageName.QUERY_EXECUTOR.value,
            details={"dialect": "sqlite", "unsupported_function": "DATE_TRUNC"},
        )
        sql_final = (
            "SELECT quarter, SUM(amount) AS total_sales "
            "FROM sales_records "
            "GROUP BY quarter "
            "ORDER BY quarter ASC;"
        )
        rows = [
            {"quarter": "2025-Q1", "total_sales": 910000.0},
            {"quarter": "2025-Q2", "total_sales": 1110000.0},
            {"quarter": "2025-Q3", "total_sales": 1610000.0},
            {"quarter": "2025-Q4", "total_sales": 1090000.0},
        ]
        echarts_option = {
            "title": {"text": "各季度公司销售总额趋势"},
            "tooltip": {"trigger": "axis"},
            "xAxis": {
                "type": "category",
                "data": ["2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4"],
            },
            "yAxis": {"type": "value", "name": "销售额 (元)"},
            "series": [
                {
                    "name": "销售总额",
                    "type": "line",
                    "smooth": True,
                    "data": [910000.0, 1110000.0, 1610000.0, 1090000.0],
                }
            ],
        }
        repair_history = [
            RepairRecord(
                attempt=1,
                failed_sql=sql_attempt_0,
                error_code=ErrorCode.UNKNOWN_COLUMN,
                error_message=err_attempt_0.message,
                repaired_sql=sql_attempt_1,
            ),
            RepairRecord(
                attempt=2,
                failed_sql=sql_attempt_1,
                error_code=ErrorCode.DIALECT_INCOMPATIBLE,
                error_message=err_attempt_1.message,
                repaired_sql=sql_final,
            ),
        ]
        return QueryResponse(
            trace_id=trace_id,
            status=PipelineStatus.SUCCESS,
            question=request.question,
            dialect=request.dialect,
            sql=sql_final,
            data=PresentationResult(
                columns=["quarter", "total_sales"],
                column_types={"quarter": "TEXT", "total_sales": "REAL"},
                rows=rows,
                row_count=len(rows),
                truncated=False,
                recommended_chart=ChartType.LINE,
                chart_config=ChartConfig(
                    chart_type=ChartType.LINE,
                    title="各季度公司销售总额趋势",
                    echarts_option=echarts_option,
                    reason="包含有序时间季度维度与数值指标，推荐折线图展示趋势。",
                ),
            ),
            error=None,
            risk_warnings=[],
            repair_count=2,
            repair_history=repair_history,
            total_duration_ms=784.6,
            token_usage=TokenUsage(prompt_tokens=980, completion_tokens=162, total_tokens=1142),
            trace=[
                TraceEvent(
                    trace_id=trace_id,
                    step_index=1,
                    stage=StageName.SCHEMA_PROVIDER,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:15:00.000000+00:00",
                    duration_ms=8.1,
                    input_summary="dialect=sqlite, policy=dev_fixture",
                    output_summary="Loaded 3 whitelisted tables",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=2,
                    stage=StageName.SQL_GENERATOR,
                    status=StageStatus.SUCCESS,
                    attempt=0,
                    started_at="2026-12-06T09:15:00.009000+00:00",
                    duration_ms=230.2,
                    input_summary=request.question,
                    output_summary=sql_attempt_0,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 230.2,
                        "prompt_version": "mock",
                        "raw_output": sql_attempt_0,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=3,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.FAILED,
                    attempt=0,
                    started_at="2026-12-06T09:15:00.240000+00:00",
                    duration_ms=6.9,
                    input_summary=sql_attempt_0,
                    output_summary="Repairable error detected: UNKNOWN_COLUMN",
                    error=err_attempt_0,
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=4,
                    stage=StageName.SQL_REPAIRER,
                    status=StageStatus.SUCCESS,
                    attempt=1,
                    started_at="2026-12-06T09:15:00.247000+00:00",
                    duration_ms=218.5,
                    input_summary="attempt=1, error=UNKNOWN_COLUMN",
                    output_summary=sql_attempt_1,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 218.5,
                        "prompt_version": "sqlrepair.v1",
                        "attempt": 1,
                        "raw_output": sql_attempt_1,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=5,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.SUCCESS,
                    attempt=1,
                    started_at="2026-12-06T09:15:00.466000+00:00",
                    duration_ms=6.5,
                    input_summary=sql_attempt_1,
                    output_summary="Mandatory post-repair AST check passed",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=6,
                    stage=StageName.QUERY_EXECUTOR,
                    status=StageStatus.FAILED,
                    attempt=1,
                    started_at="2026-12-06T09:15:00.473000+00:00",
                    duration_ms=14.3,
                    input_summary=sql_attempt_1,
                    output_summary="Runtime dialect error: no such function DATE_TRUNC",
                    error=err_attempt_1,
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=7,
                    stage=StageName.SQL_REPAIRER,
                    status=StageStatus.SUCCESS,
                    attempt=2,
                    started_at="2026-12-06T09:15:00.488000+00:00",
                    duration_ms=255.8,
                    input_summary="attempt=2, error=DIALECT_INCOMPATIBLE",
                    output_summary=sql_final,
                    metadata={
                        "provider": "mock",
                        "model": "mock-llm",
                        "latency_ms": 255.8,
                        "prompt_version": "sqlrepair.v1",
                        "attempt": 2,
                        "raw_output": sql_final,
                    },
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=8,
                    stage=StageName.SQL_VALIDATOR,
                    status=StageStatus.SUCCESS,
                    attempt=2,
                    started_at="2026-12-06T09:15:00.744000+00:00",
                    duration_ms=6.2,
                    input_summary=sql_final,
                    output_summary="Mandatory post-repair AST check passed",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=9,
                    stage=StageName.QUERY_EXECUTOR,
                    status=StageStatus.SUCCESS,
                    attempt=2,
                    started_at="2026-12-06T09:15:00.751000+00:00",
                    duration_ms=26.4,
                    input_summary="readonly=True, max_rows=100",
                    output_summary="Returned 4 rows (truncated=False)",
                ),
                TraceEvent(
                    trace_id=trace_id,
                    step_index=10,
                    stage=StageName.RESULT_PRESENTER,
                    status=StageStatus.SUCCESS,
                    attempt=2,
                    started_at="2026-12-06T09:15:00.778000+00:00",
                    duration_ms=11.7,
                    input_summary="4 rows x 2 columns",
                    output_summary="Recommended presentation: line",
                ),
            ],
        )
