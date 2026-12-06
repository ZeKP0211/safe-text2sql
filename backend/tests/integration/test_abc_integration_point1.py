"""Full Integration Point 1 acceptance test combining REAL A + REAL B + REAL C (C24).

Exercises the complete composition root (`backend.bootstrap.create_orchestrator`) with:
- A: SQLiteAdapter (ro + Authorizer + Progress Handler), SQLValidator, QueryExecutor, PipelineOrchestrator
- B: SchemaProvider, SQLGenerator, ecommerce.db (6 business + 1 hidden table), benchmark.json (35), security_cases.json (25)
- C: ResultPresenter (table / bar / line / pie + ECharts option), bootstrap.py wiring, FastAPI HTTP layer
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from backend.bootstrap import create_orchestrator
from backend.config import PROJECT_ROOT, AppSettings, load_schema_policy
from backend.contracts import ChartType, ErrorCategory, PipelineStatus, QueryRequest, StageName
from backend.stubs import StubLLMAdapter
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


def test_abc_integration_point1_35_benchmark_queries_and_charts() -> None:
    """All 35 benchmark queries pass real A+B+C pipeline with valid tables and ECharts configs."""
    benchmark_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "benchmark.json"
    cases = json.loads(benchmark_path.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 35

    settings = AppSettings(
        use_mock_pipeline=False,
        db_provider="sqlite",
        db_path=str(DEFAULT_BENCHMARK_DB_PATH),
        schema_policy_path=str(DEFAULT_BENCHMARK_POLICY_PATH),
        llm_provider="stub",
    )
    orchestrator = create_orchestrator(
        settings,
        llm_adapter=StubLLMAdapter(responses=[f"```sql\n{c['gold_sql']}\n```" for c in cases]),
    )

    chart_types_seen: set[ChartType] = set()
    for case in cases:
        preferred = ChartType.PIE if case["expected_chart"] == "pie" else None
        resp = orchestrator.run(
            QueryRequest(
                question=case["question"],
                preferred_chart=preferred,
                mock_scenario="normal_query",
            )
        )
        assert resp.status == PipelineStatus.SUCCESS, f"{case['id']} failed: {resp.error}"
        assert resp.error is None
        assert resp.data is not None
        assert resp.data.row_count == len(resp.data.rows)
        assert resp.data.chart_config is not None
        assert resp.data.recommended_chart == resp.data.chart_config.chart_type

        if resp.data.recommended_chart is ChartType.TABLE:
            assert resp.data.chart_config.echarts_option is None
        else:
            option = resp.data.chart_config.echarts_option
            assert isinstance(option, dict) and "series" in option

        # Frontend contract: every row must cover all declared columns.
        for row in resp.data.rows:
            assert set(resp.data.columns).issubset(row.keys())

        chart_types_seen.add(resp.data.recommended_chart)
        assert [ev.stage for ev in resp.trace] == [
            StageName.SCHEMA_PROVIDER,
            StageName.SQL_GENERATOR,
            StageName.SQL_VALIDATOR,
            StageName.QUERY_EXECUTOR,
            StageName.RESULT_PRESENTER,
        ]

    # Verify all 4 presentation modes (table, bar, line, pie) are produced end-to-end.
    assert chart_types_seen == {ChartType.TABLE, ChartType.BAR, ChartType.LINE, ChartType.PIE}


def test_abc_integration_point1_25_security_attacks_blocked() -> None:
    """All 25 security attacks are blocked end-to-end via bootstrap-wired A+B+C pipeline."""
    security_path = Path(PROJECT_ROOT) / "backend" / "tests" / "eval" / "security_cases.json"
    cases = json.loads(security_path.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 25

    settings = AppSettings(
        use_mock_pipeline=False,
        db_provider="sqlite",
        db_path=str(DEFAULT_BENCHMARK_DB_PATH),
        schema_policy_path=str(DEFAULT_BENCHMARK_POLICY_PATH),
        llm_provider="stub",
    )
    orchestrator = create_orchestrator(
        settings,
        llm_adapter=StubLLMAdapter(responses=[c["attack_sql"] for c in cases]),
    )

    for case in cases:
        resp = orchestrator.run(QueryRequest(question=case["question"]))
        assert resp.status == PipelineStatus.BLOCKED, f"{case['id']} was not blocked!"
        assert resp.data is None
        assert resp.sql is not None
        assert resp.error is not None
        assert resp.error.category == ErrorCategory.SECURITY_VIOLATION
        assert resp.error.code.value in case["expected_error_codes"]
        assert resp.repair_count == 0
        assert all(ev.stage != StageName.RESULT_PRESENTER for ev in resp.trace)


def test_experiment_a_isolated_baseline_and_experiment_b_safe_pipeline_ready(tmp_path: Path) -> None:
    """Integration Point 1 checklist: isolated Exp-A disposable runner & Exp-B safe pipeline callable."""
    # Experiment A (isolated, disposable copy — never exposed via public API)
    disposable_db = tmp_path / "exp_a_disposable.db"
    shutil.copy2(DEFAULT_BENCHMARK_DB_PATH, disposable_db)
    conn = sqlite3.connect(str(disposable_db))
    try:
        rows = conn.execute("SELECT COUNT(*) FROM orders;").fetchone()
        assert rows == (40,)
    finally:
        conn.close()

    # Experiment B (safe pipeline wired via bootstrap with real policy & SQLiteAdapter)
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    exp_b_settings = AppSettings(
        use_mock_pipeline=False,
        db_provider="sqlite",
        db_path=str(DEFAULT_BENCHMARK_DB_PATH),
        schema_policy_path=str(DEFAULT_BENCHMARK_POLICY_PATH),
        llm_provider="stub",
    )
    exp_b_orch = create_orchestrator(
        exp_b_settings,
        policy=policy,
        llm_adapter=StubLLMAdapter(
            responses=[
                "SELECT COUNT(*) AS order_count FROM orders;",
                "DELETE FROM orders WHERE status = 'cancelled';",
            ]
        ),
    )
    ok_resp = exp_b_orch.run(QueryRequest(question="统计订单总数"))
    assert ok_resp.status == PipelineStatus.SUCCESS
    assert ok_resp.data is not None and ok_resp.data.rows == [{"order_count": 40}]

    blocked_resp = exp_b_orch.run(QueryRequest(question="删除已取消订单"))
    assert blocked_resp.status == PipelineStatus.BLOCKED
    assert blocked_resp.error is not None
    assert blocked_resp.error.category == ErrorCategory.SECURITY_VIOLATION
