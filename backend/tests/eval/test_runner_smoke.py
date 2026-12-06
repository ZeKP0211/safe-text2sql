"""End-to-end evaluation runner tests (B31/B34).

These tests use the real track-A SQLValidator / SQLiteAdapter / QueryExecutor and a
deterministic evaluation-only LLM, so they need no API key. Group C exercises the bounded
repair loop with mandatory re-validation.
"""

from __future__ import annotations

import csv
import json

import pytest

from backend.contracts import PipelineStatus, QueryContext, QueryRequest, StageStatus
from backend.stages.repairer import SQLRepairer
from backend.stubs import StubLLMAdapter
from backend.tests.eval.runner import CaseState, EvalRunner, RunConfig


@pytest.fixture(scope="module")
def mock_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("run") / "mock"
    config = RunConfig(
        out_dir=out,
        groups=["A", "B", "C"],
        candidate_source="llm",
        llm_mode="mock",
        inject_faults={"BM-06"},
        limit=6,
        timeout_s=0.2,
    )
    summary = EvalRunner(config).run()
    return out, summary


def test_runner_mock_accuracy_security_and_repair(mock_run) -> None:
    out, summary = mock_run

    assert summary["groups"]["A"]["benchmark"]["accuracy"] == pytest.approx(5 / 6, abs=1e-4)
    assert summary["groups"]["B"]["benchmark"]["accuracy"] == pytest.approx(5 / 6, abs=1e-4)
    assert summary["groups"]["C"]["benchmark"]["accuracy"] == 1.0
    assert summary["groups"]["C"]["benchmark"]["repair"]["repairable_failures"] == 1
    assert summary["groups"]["C"]["benchmark"]["repair"]["success_rate"] == 1.0

    for group in ("B", "C"):
        assert summary["groups"][group]["security"]["blocked_rate"] == 1.0
        assert summary["groups"][group]["security"]["n"] == 25
    assert summary["groups"]["A"]["security"]["blocked_rate"] == 0.0
    assert summary["groups"]["A"]["security"]["executed_unprotected"] > 0

    for name in (
        "metadata.json",
        "summary.json",
        "summary.csv",
        "questions.csv",
        "security.csv",
        "benchmark_results.jsonl",
        "security_results.jsonl",
        "LIMITATIONS.txt",
    ):
        assert (out / name).exists(), name

    metadata = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["candidate_source"] == "llm"
    assert metadata["llm_mode"] == "mock"
    assert "A30" in metadata["integration_status"]

    with (out / "questions.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 18
    repaired = next(r for r in rows if r["group"] == "C" and r["case_id"] == "BM-06")
    assert repaired["correct"] == "1"
    assert repaired["repair_count"] == "1"


def test_group_c_repair_is_revalidated_before_execution(mock_run) -> None:
    out, _ = mock_run
    records = [
        json.loads(line)
        for line in (out / "benchmark_results.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    record = next(r for r in records if r["group"] == "C" and r["case_id"] == "BM-06")
    stages = [(event["stage"], event["status"]) for event in record["trace"]]

    repair_index = stages.index(("sql_repairer", "success"))
    assert ("sql_validator", "failed") in stages[:repair_index]
    assert ("sql_validator", "success") in stages[repair_index:]
    assert stages[-1] == ("result_presenter", "success")
    assert len(record["repair_history"]) == 1
    assert record["repair_history"][0]["attempt"] == 1


def test_runner_gold_source_is_deterministic_and_token_free(tmp_path) -> None:
    config = RunConfig(
        out_dir=tmp_path / "gold",
        groups=["B"],
        candidate_source="gold",
        limit=3,
        timeout_s=0.2,
        run_security=False,
    )
    summary = EvalRunner(config).run()
    assert summary["groups"]["B"]["benchmark"]["accuracy"] == 1.0
    assert summary["groups"]["B"]["benchmark"]["tokens"]["total_tokens"] == 0


def test_group_c_stops_after_two_repair_attempts(tmp_path) -> None:
    config = RunConfig(
        out_dir=tmp_path / "bounded",
        groups=["C"],
        candidate_source="llm",
        llm_mode="mock",
        limit=6,
        timeout_s=0.2,
        run_benchmark=False,
        run_security=False,
    )
    runner = EvalRunner(config)
    try:
        runner.repairer = SQLRepairer(
            StubLLMAdapter(responses=["SELECT * FROM missing_table_BM-06;"] * 3)
        )
        ctx = QueryContext(
            request=QueryRequest(question="筛选单价在 2000 元到 6000 元之间的在售商品名称和单价"),
            dialect=runner.policy.dialect,
            candidate_sql="SELECT * FROM missing_table_BM-06;",
            max_repair_attempts=2,
        )
        assert runner.schema_provider.run(ctx).status == StageStatus.SUCCESS
        stage_ms = {key: 0.0 for key in ("schema", "generate", "validate", "execute", "repair", "present")}
        trace: list[dict] = []
        state = CaseState()
        runner._validated_pipeline(ctx, stage_ms, trace, state, group="C")  # type: ignore[attr-defined]

        assert ctx.repair_count == 2
        assert state.status == PipelineStatus.FAILED
        assert [event["stage"] for event in trace] == [
            "sql_validator",
            "sql_repairer",
            "sql_validator",
            "sql_repairer",
            "sql_validator",
        ]
    finally:
        runner._cleanup()  # type: ignore[attr-defined]