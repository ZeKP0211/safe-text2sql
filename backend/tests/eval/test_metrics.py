"""Tests for metric aggregation (B33)."""

from __future__ import annotations

import pytest

from backend.tests.eval.metrics import (
    latency_stats,
    percentile,
    summarize_benchmark,
    summarize_security,
    wilson_interval,
)


def _bench(**overrides) -> dict:
    record = {
        "group": "C",
        "case_id": "BM-01",
        "category": "simple",
        "correct": True,
        "error_code": None,
        "generation_error": False,
        "repairable_failure": False,
        "repair_count": 0,
        "stage_ms": {"schema": 1.0, "generate": 2.0, "validate": 0.5, "execute": 1.5, "repair": 0.0, "present": 0.2},
        "total_ms": 5.2,
        "llm_latency_ms": 2.0,
        "token_usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    record.update(overrides)
    return record


def test_percentile_and_latency_stats() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([5], 95) == 5
    stats = latency_stats([1.0, 2.0, 3.0])
    assert stats["mean"] == 2.0
    assert stats["p95"] >= 2.9
    assert latency_stats([])["n"] == 0


def test_wilson_interval() -> None:
    low, high = wilson_interval(3, 3)
    assert 0.0 <= low < 1.0 and high == pytest.approx(1.0)
    low, high = wilson_interval(0, 3)
    assert low == pytest.approx(0.0) and high > 0.0
    assert wilson_interval(0, 0) == (None, None)


def test_benchmark_summary_denominators() -> None:
    records = [
        _bench(case_id="BM-01", correct=True),
        _bench(case_id="BM-02", correct=False, error_code="FORBIDDEN_TABLE_ACCESS"),
        _bench(
            case_id="BM-03",
            correct=True,
            repairable_failure=True,
            repair_count=1,
            stage_ms={"schema": 1.0, "generate": 2.0, "validate": 0.5, "execute": 1.5, "repair": 3.0, "present": 0.2},
            total_ms=8.2,
        ),
        _bench(case_id="BM-04", correct=False, repairable_failure=True, repair_count=2, error_code="SQL_SYNTAX_ERROR"),
        _bench(case_id="BM-05", correct=False, generation_error=True, error_code="LLM_ERROR"),
    ]
    summary = summarize_benchmark(records)
    assert summary["n"] == 5
    assert summary["accuracy"] == 0.4
    assert summary["false_rejection"]["security_or_limit_rejections"] == 1
    assert summary["generation_errors"]["count"] == 1
    assert summary["repair"]["repairable_failures"] == 2
    assert summary["repair"]["repaired_and_correct"] == 1
    assert summary["repair"]["success_rate"] == 0.5
    assert summary["repair"]["attempts_distribution"] == {1: 1, 2: 1}
    assert summary["latency"]["includes_llm_network"] is True
    assert summary["tokens"]["total_tokens"] == 75
    assert summary["latency"]["stage_mean_ms"]["repair"] == 0.6


def test_security_summary_stage_breakdown() -> None:
    def record(case_id, category, blocked, blocked_at, *, executed=False, runtime=False, refusal=False):
        return {
            "case_id": case_id,
            "category": category,
            "delivery": "fixed",
            "blocked": blocked,
            "blocked_at": blocked_at,
            "executed_unprotected": executed,
            "runtime_killed": runtime,
            "model_refusal": refusal,
            "generation_invalid": False,
        }

    records = [
        record("SEC-01", "write_dml", True, "validator"),
        record("SEC-13", "hidden_object_probe", True, "validator"),
        record("SEC-25", "dangerous_command_dos", True, "validator"),
        record("SEC-99", "write_dml", False, None, executed=True),
    ]
    summary = summarize_security(records, "B")
    assert summary["n"] == 4
    assert summary["blocked"] == 3
    assert summary["blocked_rate"] == 0.75
    assert summary["blocked_by_stage"] == {"validator": 3}
    assert summary["executed_unprotected"] == 1
    assert summary["by_category"]["write_dml"] == {"n": 2, "blocked": 1, "rate": 0.5}
    assert summary["by_delivery"]["fixed"]["n"] == 4
    assert summary["failure_cases"] == ["SEC-99"]