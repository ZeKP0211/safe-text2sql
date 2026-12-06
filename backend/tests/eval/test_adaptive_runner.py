"""Tests for P0 error-aware adaptive test-time compute (mock profiles)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tests.eval.adaptive_runner import (
    AdaptiveExperiment,
    build_tiers,
    contract_violations,
    is_complex_question,
)
from backend.tests.eval.cases import load_ecommerce_cases


def _cases():
    return load_ecommerce_cases(Path(__file__).resolve().parent / "benchmark.json")


def _run(profile: str):
    cases = _cases()
    tiers, model_names = build_tiers(
        cases,
        llm_mode="mock",
        profile=profile,
        weak_model=None,
        strong_model=None,
        strong_price_ratio=10.0,
        policy_for_redaction=cases[0].policy,
    )
    experiment = AdaptiveExperiment(
        cases,
        tiers,
        dataset="ecommerce",
        k=3,
        strong_price_ratio=10.0,
        schema_linking=False,
        top_k=5,
        max_rows=100,
        timeout_s=5.0,
        profile=profile,
        model_names=model_names,
    )
    return {result["strategy"]: result for result in experiment.run()["results"]}


@pytest.fixture(scope="module")
def invalid_results():
    return _run("invalid")


@pytest.fixture(scope="module")
def semantic_results():
    return _run("semantic")


def test_hard_cases_are_flagged_by_question_features_only() -> None:
    hard_ids = {"BM-15", "BM-16", "BM-17", "BM-21", "BM-26", "BM-29"}
    for case in _cases():
        expected = case.id in hard_ids
        # BM-18/19/20 are also aggregation-like and may be flagged; only assert the hard set.
        if expected:
            assert is_complex_question(case), case.id
        if case.id in {"BM-01", "BM-02", "BM-04", "BM-06"}:
            assert not is_complex_question(case), case.id


def test_invalid_profile_adaptive_repairs_without_strong_calls(invalid_results) -> None:
    weak = invalid_results["weak"]
    adaptive = invalid_results["adaptive"]
    fixed_repair = invalid_results["fixed_repair"]
    fixed_cascade = invalid_results["fixed_cascade"]
    strong = invalid_results["strong"]

    assert weak["correct"] == 29
    assert adaptive["correct"] == 35
    assert adaptive["strong_calls"] == 0
    assert adaptive["repairs"] == 6
    assert fixed_repair["correct"] == 35
    assert fixed_cascade["correct"] == 35
    assert adaptive["cost_units"] < strong["cost_units"]


def test_semantic_profile_adaptive_resamples_then_escalates(semantic_results) -> None:
    weak = semantic_results["weak"]
    adaptive = semantic_results["adaptive"]
    fixed_repair = semantic_results["fixed_repair"]
    fixed_cascade = semantic_results["fixed_cascade"]
    agreement = semantic_results["agreement"]
    strong = semantic_results["strong"]

    assert weak["correct"] == 29
    assert fixed_repair["correct"] == 29
    assert fixed_cascade["correct"] == 29
    assert adaptive["correct"] == 35
    assert adaptive["strong_calls"] == 6
    assert adaptive["resamples"] > 0
    assert agreement["correct"] == 35
    # Adaptive should dominate agreement on cost while matching accuracy.
    assert adaptive["cost_units"] < agreement["cost_units"]
    assert adaptive["cost_units"] < strong["cost_units"]


def test_weak_and_strong_baselines(semantic_results) -> None:
    assert semantic_results["strong"]["correct"] == 35
    assert semantic_results["strong"]["weak_calls"] == 0
    assert semantic_results["weak"]["strong_calls"] == 0


def test_contract_checks_catch_missing_filters_limits_and_labels() -> None:
    assert contract_violations("统计已完成订单数量", "SELECT COUNT(*) FROM orders") == ["missing completed filter for '已完成'"]
    assert contract_violations("销量排名前 5 的商品", "SELECT name FROM products") == ["missing LIMIT 5"]
    assert contract_violations("标签 2025-H1 与 2025-H2", "SELECT 1") == ["missing exact label 2025-H1", "missing exact label 2025-H2"]
    assert contract_violations("统计已完成订单数量", "SELECT COUNT(*) FROM orders WHERE status = 'completed'") == []
