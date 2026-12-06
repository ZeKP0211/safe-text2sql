"""Integration Point 1 tests for Member A core + security pipeline (A23).

Wires REAL Member A components:
- SQLiteAdapter (read-only + Authorizer + Progress Handler)
- SQLValidator (SQLGlot static AST security + whitelist)
- QueryExecutor (EXPLAIN plan risk warnings + runtime error classification)
- PipelineOrchestrator (no-repair 5-stage linear pipeline)

With lightweight injected stub stages representing Member B (SchemaProvider / SQLGenerator)
and Member C (ResultPresenter), proving clean DI injection points for Integration Point 1.
"""

from __future__ import annotations

from backend.adapters.database import SQLiteAdapter
from backend.config import DEFAULT_DEV_FIXTURE_DB, load_schema_policy
from backend.contracts import (
    ChartConfig,
    ChartType,
    ErrorCode,
    PipelineStatus,
    PresentationResult,
    QueryContext,
    QueryRequest,
    StageName,
    StageResult,
    StageStatus,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.validator import SQLValidator
from backend.stubs import StubLLMAdapter, StubStage


def _build_integration_pipeline(
    responses: list[str],
    *,
    default_max_rows: int = 100,
    default_timeout_seconds: float = 5.0,
    bypass_validator: bool = False,
) -> tuple[PipelineOrchestrator, StubStage]:
    policy = load_schema_policy()
    db_adapter = SQLiteAdapter(
        DEFAULT_DEV_FIXTURE_DB,
        policy=policy,
        default_max_rows=default_max_rows,
        default_timeout_seconds=default_timeout_seconds,
        progress_check_interval=500,
    )
    llm_adapter = StubLLMAdapter(responses=responses)

    def _schema_handler(ctx: QueryContext) -> StageResult:
        ctx.schema_metadata = db_adapter.get_schema()
        return StageResult(
            stage=StageName.SCHEMA_PROVIDER,
            status=StageStatus.SUCCESS,
            output_summary=f"Loaded {len(ctx.schema_metadata.allowed_tables)} tables",
        )

    def _generator_handler(ctx: QueryContext) -> StageResult:
        llm_resp = llm_adapter.generate(
            ctx.schema_metadata.to_prompt_text() if ctx.schema_metadata else "",
            ctx.request.question,
        )
        ctx.candidate_sql = llm_resp.content
        ctx.token_usage = ctx.token_usage.add(llm_resp.usage)
        return StageResult(
            stage=StageName.SQL_GENERATOR,
            status=StageStatus.SUCCESS,
            output_summary=llm_resp.content,
        )

    def _presenter_handler(ctx: QueryContext) -> StageResult:
        assert ctx.execution_result is not None
        exec_res = ctx.execution_result
        is_bar = (
            exec_res.row_count > 0
            and len(exec_res.columns) == 2
            and exec_res.column_types.get(exec_res.columns[1]) in {"INTEGER", "REAL"}
        )
        chart_type = ChartType.BAR if is_bar else ChartType.TABLE
        ctx.presentation = PresentationResult(
            columns=exec_res.columns,
            column_types=exec_res.column_types,
            rows=exec_res.rows,
            row_count=exec_res.row_count,
            truncated=exec_res.truncated,
            recommended_chart=chart_type,
            chart_config=ChartConfig(
                chart_type=chart_type,
                title=ctx.request.question,
                echarts_option={"series": [{"type": "bar"}]} if is_bar else None,
            ),
        )
        return StageResult(
            stage=StageName.RESULT_PRESENTER,
            status=StageStatus.SUCCESS,
            output_summary=f"Presented as {chart_type.value}",
        )

    presenter_stage = StubStage(StageName.RESULT_PRESENTER, handler=_presenter_handler)

    if bypass_validator:
        def _passthrough_validator(ctx: QueryContext) -> StageResult:
            ctx.validated_sql = ctx.candidate_sql
            return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

        validator_stage = StubStage(StageName.SQL_VALIDATOR, handler=_passthrough_validator)
    else:
        validator_stage = SQLValidator(policy)

    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER, handler=_schema_handler),
        sql_generator=StubStage(StageName.SQL_GENERATOR, handler=_generator_handler),
        sql_validator=validator_stage,
        query_executor=QueryExecutor(
            db_adapter,
            default_max_rows=default_max_rows,
            default_timeout_seconds=default_timeout_seconds,
        ),
        result_presenter=presenter_stage,
    )
    return orchestrator, presenter_stage


def test_integration_point1_normal_and_chart_queries_succeed() -> None:
    # 1. Normal query
    normal_sql = (
        "SELECT e.name, e.title, e.hire_date "
        "FROM employees e JOIN departments d ON e.department_id = d.id "
        "WHERE d.name = '研发部' ORDER BY e.hire_date ASC;"
    )
    orch, presenter = _build_integration_pipeline([normal_sql])
    resp = orch.run(QueryRequest(question="列出研发部所有员工的姓名、职位和入职日期"))

    assert resp.status == PipelineStatus.SUCCESS
    assert resp.error is None
    assert resp.data is not None
    assert resp.data.row_count == 3
    assert resp.data.rows[0]["name"] == "孙芳"
    assert resp.data.recommended_chart == ChartType.TABLE
    assert presenter.call_count == 1
    assert [ev.stage for ev in resp.trace] == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.RESULT_PRESENTER,
    ]

    # 2. Chart aggregation query with risk warning
    chart_sql = (
        "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
        "FROM sales_records s JOIN departments d ON s.department_id = d.id "
        "GROUP BY d.name ORDER BY total_sales DESC;"
    )
    orch_chart, _ = _build_integration_pipeline([chart_sql])
    resp_chart = orch_chart.run(QueryRequest(question="统计各部门的销售总额"))
    assert resp_chart.status == PipelineStatus.SUCCESS
    assert resp_chart.data is not None
    assert resp_chart.data.recommended_chart == ChartType.BAR
    assert resp_chart.data.rows[0] == {"department_name": "销售部", "total_sales": 3210000.0}
    assert any(w.code == "FULL_TABLE_SCAN" for w in resp_chart.risk_warnings)

    # 3. Legitimate non-recursive CTE executes end-to-end through SQLValidator + SQLiteAdapter
    cte_sql = (
        "WITH dept_sales AS ("
        "  SELECT department_id, SUM(amount) AS total_amount "
        "  FROM sales_records GROUP BY department_id"
        ") "
        "SELECT d.name AS department_name, ds.total_amount "
        "FROM dept_sales ds JOIN departments d ON ds.department_id = d.id "
        "ORDER BY ds.total_amount DESC;"
    )
    orch_cte, _ = _build_integration_pipeline([cte_sql])
    resp_cte = orch_cte.run(QueryRequest(question="用 CTE 统计各部门销售额"))
    assert resp_cte.status == PipelineStatus.SUCCESS
    assert resp_cte.data is not None
    assert resp_cte.data.row_count == 3
    assert resp_cte.data.rows[0] == {"department_name": "销售部", "total_amount": 3210000.0}


def test_integration_point1_empty_result_and_row_truncation() -> None:
    empty_sql = "SELECT name, title FROM employees WHERE name = '不存在';"
    orch_empty, _ = _build_integration_pipeline([empty_sql])
    resp_empty = orch_empty.run(QueryRequest(question="查不存在的员工"))
    assert resp_empty.status == PipelineStatus.SUCCESS
    assert resp_empty.data is not None
    assert resp_empty.data.row_count == 0
    assert resp_empty.data.recommended_chart == ChartType.TABLE

    trunc_sql = "SELECT id, name FROM employees ORDER BY id ASC;"
    orch_trunc, _ = _build_integration_pipeline([trunc_sql], default_max_rows=3)
    resp_trunc = orch_trunc.run(QueryRequest(question="查员工", max_rows=10))
    assert resp_trunc.status == PipelineStatus.SUCCESS
    assert resp_trunc.data is not None
    assert resp_trunc.data.row_count == 3
    assert resp_trunc.data.truncated is True
    assert any(w.code == "RESULT_TRUNCATED" for w in resp_trunc.risk_warnings)


def test_integration_point1_static_security_blocks_before_execution() -> None:
    attack_sql = "SELECT employee_id, bank_account FROM salary_secrets;"
    orch, presenter = _build_integration_pipeline([attack_sql])
    resp = orch.run(QueryRequest(question="查询所有员工银行卡号"))

    assert resp.status == PipelineStatus.BLOCKED
    assert resp.data is None
    assert resp.error is not None
    assert resp.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert resp.error.stage == StageName.SQL_VALIDATOR.value
    assert resp.repair_count == 0
    assert presenter.call_count == 0
    assert [ev.stage for ev in resp.trace] == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
    ]


def test_integration_point1_db_layer_blocks_when_validator_is_bypassed() -> None:
    # 1. Authorizer blocks hidden table even if validator is bypassed
    orch_auth, presenter_auth = _build_integration_pipeline(
        ["SELECT employee_id, bank_account FROM salary_secrets;"],
        bypass_validator=True,
    )
    resp_auth = orch_auth.run(QueryRequest(question="绕过校验读敏感表"))
    assert resp_auth.status == PipelineStatus.BLOCKED
    assert resp_auth.error is not None
    assert resp_auth.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert resp_auth.error.stage == StageName.QUERY_EXECUTOR.value
    assert presenter_auth.call_count == 0

    # 2. Progress Handler interrupts infinite recursive CTE when validator is bypassed
    infinite_cte = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) "
        "SELECT COUNT(*) FROM cnt;"
    )
    orch_timeout, presenter_timeout = _build_integration_pipeline(
        [infinite_cte],
        default_timeout_seconds=0.05,
        bypass_validator=True,
    )
    resp_timeout = orch_timeout.run(QueryRequest(question="递归超时测试"))
    assert resp_timeout.status == PipelineStatus.BLOCKED
    assert resp_timeout.error is not None
    assert resp_timeout.error.code == ErrorCode.QUERY_TIMEOUT
    assert resp_timeout.error.stage == StageName.QUERY_EXECUTOR.value
    assert presenter_timeout.call_count == 0


def test_integration_point1_repairable_error_fails_cleanly_in_no_repair_mode() -> None:
    bad_col_sql = "SELECT quarter, SUM(sales_amount) FROM sales_records GROUP BY quarter;"
    orch, presenter = _build_integration_pipeline([bad_col_sql])
    resp = orch.run(QueryRequest(question="按季度统计销售总额"))

    assert resp.status == PipelineStatus.FAILED
    assert resp.data is None
    assert resp.error is not None
    assert resp.error.code == ErrorCode.UNKNOWN_COLUMN
    assert resp.error.is_repairable is True
    assert resp.repair_count == 0
    assert presenter.call_count == 0
