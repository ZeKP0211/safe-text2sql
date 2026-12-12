"""Tests for the pure-Python router artifact and feature extraction."""

from __future__ import annotations

import json

from backend.api.main import _auto_route_with_model
from backend.config import AppSettings
from backend.contracts import (
    ExecutionResult,
    PipelineStatus,
    PresentationResult,
    QueryRequest,
    QueryResponse,
)
from backend.routing.features import extract_router_features
from backend.routing.model import RouterModel, load_router_model


def _model(threshold: float = 0.5) -> RouterModel:
    return RouterModel(
        features=["rows", "fanout"],
        mean=[0.0, 0.0],
        scale=[1.0, 1.0],
        coef=[0.0, 2.0],
        intercept=0.0,
        threshold=threshold,
    )


def test_probability_is_monotone_in_positive_coefficient() -> None:
    model = _model()
    low = model.probability({"rows": 0, "fanout": 0})
    high = model.probability({"rows": 0, "fanout": 1})
    assert low == 0.5
    assert high > low


def test_artifact_roundtrip(tmp_path) -> None:
    payload = {
        "features": ["a", "b"],
        "scaler_mean": [1.0, 2.0],
        "scaler_scale": [2.0, 0.0],
        "coef": [0.5, -0.25],
        "intercept": 0.1,
        "threshold": 0.6,
        "meta": {"n": 10},
    }
    path = tmp_path / "model.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    model = load_router_model(path)
    assert model is not None
    assert model.threshold == 0.6
    assert model.probability({"a": 1.0, "b": 2.0}) == model.probability({"a": 1.0, "b": 2.0})
    # scale 0 is treated as 1.0 instead of dividing by zero
    assert 0.0 < model.probability({"a": 3.0, "b": 2.0}) < 1.0
    assert load_router_model(tmp_path / "missing.json") is None


def test_features_flag_fanout_and_coverage_gap() -> None:
    result = ExecutionResult(
        columns=["department", "per_capita_sales"],
        rows=[
            {"department": "销售部", "per_capita_sales": 1605000.0},
            {"department": "研发部", "per_capita_sales": 266666.67},
            {"department": "市场部", "per_capita_sales": 355000.0},
        ],
        row_count=3,
    )
    features = extract_router_features(
        "每个部门的人均销售额是多少",
        "SELECT d.name, SUM(s.amount)/COUNT(e.id) FROM departments d "
        "JOIN employees e ON e.department_id=d.id "
        "JOIN sales_records s ON s.department_id=d.id GROUP BY d.id",
        result,
        {"部门": 4},
    )
    assert features["guard_fanout"] == 1.0
    assert features["guard_coverage_short"] == 1.0
    assert features["q_percapita"] == 1.0
    assert features["res_rows"] == 3.0


def test_features_cover_topn_shortfall() -> None:
    result = ExecutionResult(columns=["quarter", "v"], rows=[], row_count=0)
    features = extract_router_features(
        "销售额最高的前两个季度",
        "SELECT quarter, SUM(amount) AS v FROM sales_records GROUP BY quarter ORDER BY v DESC LIMIT 2",
        result,
    )
    assert features["guard_topn_short"] == 1.0
    assert features["m_topn"] == 1.0


def _response(status: PipelineStatus, *, rows: int = 4) -> QueryResponse:
    data = None
    if status == PipelineStatus.SUCCESS:
        data = PresentationResult(
            columns=["department", "total_sales"],
            rows=[{"department": f"d{index}", "total_sales": index} for index in range(rows)],
            row_count=rows,
        )
    return QueryResponse(
        trace_id="t",
        status=status,
        question="每个部门的销售总额",
        dialect="sqlite",
        sql="SELECT d.name, SUM(s.amount) FROM departments d JOIN sales_records s ON s.department_id=d.id GROUP BY d.id",
        data=data,
    )


def test_auto_route_keeps_security_and_failure_invariants() -> None:
    settings = AppSettings(use_mock_pipeline=True)
    request = QueryRequest(question="每个部门的销售总额", model_tier="auto")
    router = RouterModel(features=["res_rows"], mean=[0.0], scale=[1.0], coef=[0.0],
                         intercept=0.0, threshold=0.5)
    escalate, reason = _auto_route_with_model(request, _response(PipelineStatus.BLOCKED), settings, router)
    assert not escalate and "安全拦截" in reason
    escalate, reason = _auto_route_with_model(request, _response(PipelineStatus.FAILED), settings, router)
    assert escalate and "未成功" in reason


def test_auto_route_uses_trained_probability() -> None:
    settings = AppSettings(use_mock_pipeline=True)
    request = QueryRequest(question="每个部门的销售总额", model_tier="auto")
    router = RouterModel(features=["res_rows"], mean=[0.0], scale=[1.0], coef=[0.0],
                         intercept=0.0, threshold=0.5)
    escalate, reason = _auto_route_with_model(request, _response(PipelineStatus.SUCCESS, rows=4), settings, router)
    assert escalate
    assert "p(weak_wrong)=0.50" in reason

    accept_router = RouterModel(features=["res_rows"], mean=[0.0], scale=[1.0], coef=[0.0],
                                intercept=0.0, threshold=0.6)
    escalate, reason = _auto_route_with_model(request, _response(PipelineStatus.SUCCESS, rows=4), settings, accept_router)
    assert not escalate
    assert "保留弱模型" in reason
