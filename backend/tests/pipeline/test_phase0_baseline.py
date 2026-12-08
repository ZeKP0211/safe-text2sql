"""Phase 0 baseline verification tests: contracts, policy, dev fixture, stubs, and api_mock.json."""

from __future__ import annotations

import ast
import json
import sqlite3
from pathlib import Path

import pytest

from backend.bootstrap import (
    create_database_adapter,
    create_llm_adapter,
    create_orchestrator,
    get_mock_scenario_prompts,
)
from backend.config import (
    DEFAULT_DEV_FIXTURE_DB,
    PROJECT_ROOT,
    AppSettings,
    load_schema_policy,
)
from backend.orchestrator import PipelineOrchestrator
from backend.contracts import (
    BaseDatabaseAdapter,
    BaseLLMAdapter,
    BasePipelineOrchestrator,
    BaseStage,
    BaseTraceRecorder,
    ChartType,
    ErrorCategory,
    ErrorCode,
    PipelineStatus,
    QueryContext,
    QueryRequest,
    QueryResponse,
    StageName,
    StageStatus,
    StructuredError,
)
from backend.stubs import (
    MOCK_SCENARIO_PROMPTS,
    PRESET_SQL_RESPONSES,
    StubDatabaseAdapter,
    StubLLMAdapter,
    StubPipelineOrchestrator,
    StubStage,
)


def test_error_code_classification_rules_are_complete_and_safe() -> None:
    # Every ErrorCode must be classified.
    for code in ErrorCode:
        assert isinstance(code.category, ErrorCategory)

    # Security violations and timeout must NEVER be repairable.
    non_repairable_security = [
        ErrorCode.NON_SELECT_STATEMENT,
        ErrorCode.MULTI_STATEMENT_INJECTION,
        ErrorCode.FORBIDDEN_TABLE_ACCESS,
        ErrorCode.FORBIDDEN_COLUMN_ACCESS,
        ErrorCode.SYSTEM_CATALOG_ACCESS,
        ErrorCode.DANGEROUS_SQL_SYNTAX,
        ErrorCode.AUTHORIZER_DENIED,
        ErrorCode.QUERY_TIMEOUT,
        ErrorCode.MAX_REPAIR_EXCEEDED,
    ]
    for code in non_repairable_security:
        assert not code.is_repairable, f"{code} must never trigger SQLRepairer"

    # Syntax/schema/dialect errors must be repairable.
    repairable = [
        ErrorCode.SQL_SYNTAX_ERROR,
        ErrorCode.UNKNOWN_COLUMN,
        ErrorCode.UNKNOWN_TABLE,
        ErrorCode.DIALECT_INCOMPATIBLE,
        ErrorCode.RUNTIME_QUERY_ERROR,
    ]
    for code in repairable:
        assert code.is_repairable, f"{code} should be repairable"

    err = StructuredError(
        code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
        message="blocked",
        stage=StageName.SQL_VALIDATOR.value,
    )
    dumped = err.model_dump(mode="json")
    assert dumped["category"] == "security_violation"
    assert dumped["is_repairable"] is False


def test_schema_policy_yaml_blocks_sensitive_table_and_column() -> None:
    policy = load_schema_policy()
    assert policy.dialect == "sqlite"
    assert policy.allowed_tables == ["departments", "employees", "sales_records"]
    assert policy.is_table_allowed("departments")
    assert policy.is_table_allowed("employees")
    assert policy.is_table_allowed("sales_records")
    assert not policy.is_table_allowed("salary_secrets")
    assert not policy.is_table_allowed("sqlite_master")

    assert policy.is_column_allowed("employees", "name")
    assert not policy.is_column_allowed("employees", "id_card")
    assert policy.limits.max_repair_attempts == 2


def test_dev_fixture_database_and_stub_database_adapter() -> None:
    assert DEFAULT_DEV_FIXTURE_DB.exists(), "data/dev_fixture.db must be generated in Phase 0"
    policy = load_schema_policy()

    db = StubDatabaseAdapter(db_path=DEFAULT_DEV_FIXTURE_DB)
    assert isinstance(db, BaseDatabaseAdapter)
    assert db.dialect == "sqlite"

    schema = db.get_schema(
        allowed_tables=policy.allowed_tables,
        allowed_columns=policy.allowed_columns,
    )
    assert set(schema.allowed_tables) == {"departments", "employees", "sales_records"}
    assert "salary_secrets" not in schema.allowed_tables
    assert "id_card" not in schema.allowed_columns["employees"]
    assert "TABLE employees" in schema.to_prompt_text()

    # Verify the SQL from normal_query & chart_query executes against dev_fixture.db and matches totals.
    dept_sales = db.execute_readonly(
        "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
        "FROM sales_records s JOIN departments d ON s.department_id = d.id "
        "GROUP BY d.name ORDER BY total_sales DESC;"
    )
    assert dept_sales.row_count == 3
    assert dept_sales.column_types == {"department_name": "TEXT", "total_sales": "REAL"}
    assert dept_sales.rows[0] == {"department_name": "销售部", "total_sales": 3210000.0}
    assert dept_sales.rows[1] == {"department_name": "研发部", "total_sales": 800000.0}
    assert dept_sales.rows[2] == {"department_name": "市场部", "total_sales": 710000.0}

    # Case-insensitive allowed_columns filtering must still hide sensitive columns.
    case_schema = db.get_schema(
        allowed_tables=["EMPLOYEES"],
        allowed_columns={"EMPLOYEES": ["ID", "NAME"]},
    )
    assert case_schema.allowed_columns == {"employees": ["id", "name"]}
    assert "id_card" not in case_schema.allowed_columns["employees"]


def test_in_memory_stub_database_llm_and_stage() -> None:
    mem_db = StubDatabaseAdapter()
    try:
        res = mem_db.execute_readonly("SELECT COUNT(*) AS cnt FROM employees;")
        assert res.rows == [{"cnt": 8}]
        assert res.column_types == {"cnt": "INTEGER"}
        with pytest.raises(sqlite3.OperationalError):
            mem_db.execute_readonly("DELETE FROM employees;")
    finally:
        mem_db.close()

    llm = StubLLMAdapter(responses=["SELECT 1;", "SELECT 2;"])
    assert isinstance(llm, BaseLLMAdapter)
    r1 = llm.generate("sys", "q1")
    r2 = llm.generate("sys", "q2")
    assert r1.content == "SELECT 1;"
    assert r2.content == "SELECT 2;"
    assert r1.usage.total_tokens > 0

    # Verify B00 preset responses cover valid, chart, syntax error, unknown column, malicious, repaired.
    assert {
        "valid_sql",
        "chart_sql",
        "syntax_error_sql",
        "unknown_column_sql",
        "malicious_sql",
        "repaired_sql",
    }.issubset(PRESET_SQL_RESPONSES.keys())
    default_llm = StubLLMAdapter()
    assert default_llm.generate("sys", "触发语法错测试").content == PRESET_SQL_RESPONSES["syntax_error_sql"]
    assert (
        default_llm.generate("sys", "触发列名错测试").content
        == PRESET_SQL_RESPONSES["unknown_column_sql"]
    )
    assert default_llm.generate("sys", "查询 salary_secrets").content == PRESET_SQL_RESPONSES["malicious_sql"]
    assert default_llm.generate("sys", "请修复此 SQL").content == PRESET_SQL_RESPONSES["repaired_sql"]

    stage = StubStage(StageName.SQL_VALIDATOR)
    assert isinstance(stage, BaseStage)
    ctx = QueryContext(request=QueryRequest(question="test"))
    stage_res = stage.run(ctx)
    assert stage_res.status == StageStatus.SUCCESS
    assert stage.call_count == 1
    assert {"start_stage", "end_stage", "get_events"}.issubset(BaseTraceRecorder.__abstractmethods__)


def test_stub_orchestrator_covers_all_four_phase0_scenarios() -> None:
    orchestrator = StubPipelineOrchestrator()
    assert isinstance(orchestrator, BasePipelineOrchestrator)

    # 1. Normal table query
    r_normal = orchestrator.run(
        QueryRequest(question=MOCK_SCENARIO_PROMPTS["normal_query"], mock_scenario="normal_query")
    )
    assert r_normal.status == PipelineStatus.SUCCESS
    assert r_normal.data is not None
    assert r_normal.data.recommended_chart == ChartType.TABLE
    assert r_normal.repair_count == 0
    assert len(r_normal.trace) == 5

    # 2. Chart query with ECharts option
    r_chart = orchestrator.run(
        QueryRequest(question=MOCK_SCENARIO_PROMPTS["chart_query"], mock_scenario="chart_query")
    )
    assert r_chart.status == PipelineStatus.SUCCESS
    assert r_chart.data is not None
    assert r_chart.data.recommended_chart == ChartType.BAR
    assert r_chart.data.chart_config is not None
    assert r_chart.data.chart_config.echarts_option is not None
    assert len(r_chart.risk_warnings) == 1

    # 3. Security blocked (must NOT enter SQLRepairer)
    r_blocked = orchestrator.run(
        QueryRequest(
            question=MOCK_SCENARIO_PROMPTS["security_blocked"],
            mock_scenario="security_blocked",
        )
    )
    assert r_blocked.status == PipelineStatus.BLOCKED
    assert r_blocked.data is None
    assert r_blocked.error is not None
    assert r_blocked.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert r_blocked.error.is_repairable is False
    assert r_blocked.repair_count == 0
    assert all(ev.stage != StageName.SQL_REPAIRER for ev in r_blocked.trace)

    # 4. Two-round controlled repair success with mandatory re-validation
    r_repaired = orchestrator.run(
        QueryRequest(
            question=MOCK_SCENARIO_PROMPTS["repaired_success"],
            mock_scenario="repaired_success",
        )
    )
    assert r_repaired.status == PipelineStatus.SUCCESS
    assert r_repaired.repair_count == 2
    assert len(r_repaired.repair_history) == 2
    assert r_repaired.data is not None
    assert r_repaired.data.recommended_chart == ChartType.LINE
    stages_order = [ev.stage for ev in r_repaired.trace]
    # Verify every SQL_REPAIRER step is immediately followed by SQL_VALIDATOR
    for idx, st in enumerate(stages_order):
        if st == StageName.SQL_REPAIRER:
            assert stages_order[idx + 1] == StageName.SQL_VALIDATOR

    # Mock workbench must also demo the raw-output block, not show "未采集".
    for response in (r_normal, r_chart, r_blocked, r_repaired):
        for event in response.trace:
            if event.stage in {StageName.SQL_GENERATOR, StageName.SQL_REPAIRER}:
                assert isinstance(event.metadata.get("raw_output"), str)
                assert event.metadata.get("provider") == "mock"


def test_docs_api_mock_json_matches_frozen_pydantic_contracts() -> None:
    mock_path = Path(PROJECT_ROOT) / "docs" / "api_mock.json"
    assert mock_path.exists(), "docs/api_mock.json must exist in Phase 0"
    payload = json.loads(mock_path.read_text(encoding="utf-8"))

    assert payload["endpoint"]["path"] == "/api/query"
    assert payload["endpoint"]["mock_switch_env"] == "USE_MOCK_PIPELINE"

    # Serialization schema must expose computed fields on StructuredError and column_types on PresentationResult.
    resp_defs = payload["endpoint"]["response_schema"]["$defs"]
    assert {"category", "is_repairable"}.issubset(resp_defs["StructuredError"]["properties"].keys())
    assert "column_types" in resp_defs["PresentationResult"]["properties"]

    scenarios = payload["scenarios"]
    assert set(scenarios.keys()) == {
        "normal_query",
        "chart_query",
        "security_blocked",
        "repaired_success",
    }
    assert scenarios == StubPipelineOrchestrator().get_all_scenario_samples()
    for name, pair in scenarios.items():
        req = QueryRequest.model_validate(pair["request"])
        resp = QueryResponse.model_validate(pair["response"])
        assert req.question == resp.question, f"Question mismatch in scenario {name}"


def test_bootstrap_composition_root_and_env_example() -> None:
    mock_settings = AppSettings(use_mock_pipeline=True)
    assert isinstance(create_orchestrator(mock_settings), StubPipelineOrchestrator)
    assert isinstance(create_database_adapter(mock_settings), StubDatabaseAdapter)
    assert isinstance(create_llm_adapter(mock_settings), StubLLMAdapter)
    assert set(get_mock_scenario_prompts().keys()) == set(MOCK_SCENARIO_PROMPTS.keys())

    real_settings = AppSettings(use_mock_pipeline=False)
    real_orch = create_orchestrator(real_settings)
    assert isinstance(real_orch, BasePipelineOrchestrator)
    assert not isinstance(real_orch, StubPipelineOrchestrator)

    env_example = Path(PROJECT_ROOT) / ".env.example"
    assert env_example.exists(), ".env.example must exist in Phase 0"
    env_text = env_example.read_text(encoding="utf-8")
    for required_var in ("USE_MOCK_PIPELINE=", "DB_PATH=", "SCHEMA_POLICY_PATH=", "OPENAI_API_KEY="):
        assert required_var in env_text

    # Verify backend/api/main.py parses cleanly even when fastapi is not yet installed.
    api_main = Path(PROJECT_ROOT) / "backend" / "api" / "main.py"
    ast.parse(api_main.read_text(encoding="utf-8"), filename=str(api_main))


def test_b01_benchmark_schema_policy_draft_is_valid_and_safe() -> None:
    draft_policy_path = Path(PROJECT_ROOT) / "data" / "benchmark_db" / "schema_policy.draft.yaml"
    draft_doc_path = Path(PROJECT_ROOT) / "data" / "benchmark_db" / "schema_draft.md"
    assert draft_policy_path.exists(), "B01 schema_policy.draft.yaml must exist"
    assert draft_doc_path.exists(), "B01 schema_draft.md must exist"

    policy = load_schema_policy(draft_policy_path)
    assert 5 <= len(policy.allowed_tables) <= 8
    assert not policy.is_table_allowed("payment_credentials")
    assert not policy.is_table_allowed("sqlite_master")
    assert policy.is_column_allowed("customers", "name")
    assert not policy.is_column_allowed("customers", "phone_number")
    assert not policy.is_column_allowed("customers", "id_card")
    assert policy.limits.max_repair_attempts == 2


def test_frontend_phase0_skeleton_files_exist() -> None:
    frontend_root = Path(PROJECT_ROOT) / "frontend"
    for rel_path in (
        "package.json",
        "tsconfig.json",
        "vite.config.ts",
        "index.html",
        "src/main.tsx",
        "src/App.tsx",
        "src/types/api.ts",
        "src/api/client.ts",
    ):
        assert (frontend_root / rel_path).exists(), f"Missing frontend skeleton file: {rel_path}"
