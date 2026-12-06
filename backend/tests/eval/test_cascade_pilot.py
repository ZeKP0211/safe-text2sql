"""Tests for the FrugalGPT-style cascade pilot (efficient-inference prototype)."""

from __future__ import annotations

from backend.tests.eval.cascade_pilot import SimulatedCascade


def test_cascade_improves_detectable_errors_and_agreement_handles_semantic_errors() -> None:
    invalid = SimulatedCascade(profile="invalid", k=3, strong_price_ratio=10.0)
    weak = invalid.run_strategy("weak")
    strong = invalid.run_strategy("strong")
    cascade = invalid.run_strategy("cascade")
    agreement = invalid.run_strategy("agreement")

    assert weak.correct == 29
    assert strong.correct == 35
    assert cascade.correct == 35
    assert cascade.strong_calls == 6
    assert agreement.correct == 35
    assert agreement.strong_calls == 6
    assert invalid.cost_units(cascade) < invalid.cost_units(strong)
    assert invalid.cost_units(agreement) < invalid.cost_units(strong)

    semantic = SimulatedCascade(profile="semantic", k=3, strong_price_ratio=10.0)
    cascade_semantic = semantic.run_strategy("cascade")
    agreement_semantic = semantic.run_strategy("agreement")

    # Validity-only verification cannot detect executable-but-wrong SQL.
    assert cascade_semantic.correct == 29
    assert cascade_semantic.strong_calls == 0
    # Agreement across K samples detects the disagreement and escalates.
    assert agreement_semantic.correct == 35
    assert agreement_semantic.strong_calls == 6
    assert semantic.cost_units(agreement_semantic) < semantic.cost_units(
        semantic.run_strategy("strong")
    )