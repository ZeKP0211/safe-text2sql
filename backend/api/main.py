"""FastAPI application entry point (Phase 0 baseline with USE_MOCK_PIPELINE switch).

Run locally after installing backend/requirements.txt:
    uvicorn backend.api.main:app --reload --port 8000

Switch modes via environment variable:
    USE_MOCK_PIPELINE=true   (default in Phase 0/1: serves 4 deterministic Stub scenarios)
    USE_MOCK_PIPELINE=false  (integration point 1+: routes to real PipelineOrchestrator)
"""

from __future__ import annotations

import logging
import os
import re
from typing import Callable, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware

from backend.bootstrap import (
    create_history_store,
    create_orchestrator,
    create_unfiltered_previewer,
    expected_group_count,
    expected_group_counts,
    get_mock_scenario_prompts,
)
from backend.config import AppSettings, get_settings
from backend.contracts import (
    BaseHistoryStore,
    BasePipelineOrchestrator,
    ExecutionResult,
    HistoryDetail,
    HistoryListResponse,
    PipelineStatus,
    QueryRequest,
    QueryResponse,
    UnfilteredSqlPreview,
)
from backend.routing.features import extract_router_features
from backend.routing.model import RouterModel, load_router_model

DEFAULT_LLM_ENDPOINT = "https://api.openai.com/v1"

logger = logging.getLogger(__name__)


def _llm_endpoint_host() -> str:
    """Expose which LLM endpoint the adapter will actually call (no secrets).

    ``--env-file`` uses ``load_dotenv(override=False)``: an ``OPENAI_BASE_URL`` already
    present in the shell silently wins over ``.env``. Surfacing the effective host in
    ``/health`` makes that mismatch visible instead of showing up as an opaque 403.
    """
    raw = os.getenv("OPENAI_BASE_URL", "").strip() or DEFAULT_LLM_ENDPOINT
    try:
        parsed = urlparse(raw if "//" in raw else f"//{raw}")
        return parsed.netloc or raw
    except ValueError:
        return raw


def _auto_should_escalate(
    request: QueryRequest, response: QueryResponse, settings: AppSettings
) -> tuple[bool, str]:
    """Deterministic auto-router: reject only clear coverage/shape failures.

    This is the deployable counterpart of the offline execution-shape verifier. It
    never escalates a security block, and it only spends a strong call when the weak
    answer is structurally incomplete for the question.
    """
    if response.status == PipelineStatus.BLOCKED:
        return False, "安全拦截，不升级"
    if response.status != PipelineStatus.SUCCESS:
        return True, "弱模型未成功，升级重试"

    data = response.data
    if data is None:
        return True, "弱模型未返回结果集"

    rows = data.row_count
    if "人均" in request.question:
        weak_sql = (response.sql or "").upper()
        if "EMPLOYEES" in weak_sql and "SALES_RECORDS" in weak_sql:
            return True, "人均指标存在 JOIN 放大风险"
    group = expected_group_count(settings, request.question)
    if group is not None:
        label, expected = group
        if rows < expected:
            return True, f"{label}覆盖不完整：{rows}/{expected}"

    match = re.search(r"前\s*(\d+)|top\s*(\d+)", request.question, re.IGNORECASE)
    if match:
        expected = int(match.group(1) or match.group(2))
        if rows < expected:
            return True, f"Top-N 行数不足：{rows}/{expected}"

    if rows == 0 and any(token in request.question for token in ("列出", "哪些", "每个", "各", "前")):
        return True, "列表类问题返回空结果"
    return False, "覆盖率与结果形状检查通过"


_ROUTER_SIGNAL_LABELS = {
    "guard_coverage_short": "分组覆盖率不足",
    "guard_topn_short": "Top-N 行数不足",
    "guard_empty_list_intent": "列表类空结果",
    "guard_fanout": "JOIN 放大风险",
    "res_empty": "结果为空",
    "m_howmany": "数量意图不匹配",
    "m_topn": "Top-N 形状不匹配",
    "m_group": "缺少分组",
    "m_order": "缺少排序",
    "m_limit": "缺少行数限制",
    "m_agg": "缺少聚合",
    "m_single": "单值意图不匹配",
    "m_list": "列表意图不匹配",
    "m_compare": "比较条件缺失",
    "m_distinct_dup": "去重后仍有重复",
    "res_null": "空值比例高",
    "res_dup": "重复行比例高",
    "res_trunc": "结果被截断",
}


def _router_signals(router: RouterModel, features: dict[str, float], limit: int = 2) -> list[str]:
    signals: list[str] = []
    for name, value in router.contributions(features):
        if value <= 0.05:
            continue
        label = _ROUTER_SIGNAL_LABELS.get(name)
        if label is None:
            if name.startswith("m_"):
                label = "意图与结果不一致"
            elif name.startswith("res_"):
                label = "结果形状异常"
            elif name.startswith("sql_"):
                label = "SQL 结构"
            else:
                label = name
        if label not in signals:
            signals.append(label)
        if len(signals) >= limit:
            break
    return signals


def _auto_route_with_model(
    request: QueryRequest,
    response: QueryResponse,
    settings: AppSettings,
    router: RouterModel,
) -> tuple[bool, str]:
    """Trained weak_wrong router; security and failure invariants stay rule-based."""
    if response.status == PipelineStatus.BLOCKED:
        return False, "安全拦截，不升级"
    if response.status != PipelineStatus.SUCCESS:
        return True, "弱模型未成功，升级重试"
    data = response.data
    if data is None:
        return True, "弱模型未返回结果集"
    result = ExecutionResult(
        columns=list(data.columns),
        column_types=dict(data.column_types),
        rows=list(data.rows),
        row_count=data.row_count,
        truncated=data.truncated,
    )
    features = extract_router_features(
        request.question,
        response.sql or "",
        result,
        expected_group_counts(settings),
    )
    probability = router.probability(features)
    if probability >= router.threshold:
        signals = _router_signals(router, features)
        suffix = f"；主要信号：{'、'.join(signals)}" if signals else ""
        return True, f"路由器 p(weak_wrong)={probability:.2f} ≥ {router.threshold:.2f}，升级强模型{suffix}"
    return False, f"路由器 p(weak_wrong)={probability:.2f} < {router.threshold:.2f}，保留弱模型"


def create_app(
    *,
    orchestrator: Optional[BasePipelineOrchestrator] = None,
    settings: Optional[AppSettings] = None,
    history_store: Optional[BaseHistoryStore] = None,
) -> FastAPI:
    """FastAPI app factory supporting clean dependency injection in tests."""
    resolved_settings = settings or get_settings()

    # An injected store always wins (tests); otherwise history follows the setting.
    # Construction performs no I/O, so importing this module never creates a file.
    store: Optional[BaseHistoryStore] = history_store
    if store is None and resolved_settings.history_enabled:
        store = create_history_store(resolved_settings)

    app = FastAPI(
        title="Safe Text-to-SQL API",
        version="0.1.0",
        description=(
            "Safe, explainable, extensible Text-to-SQL query service "
            "(Phase 0 frozen OpenAPI contract)."
        ),
    )

    allow_wildcard = "*" in resolved_settings.cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=not allow_wildcard,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "use_mock_pipeline": resolved_settings.use_mock_pipeline,
            "db_provider": resolved_settings.db_provider,
            "llm_provider": resolved_settings.llm_provider,
            "llm_model": resolved_settings.llm_model,
            "llm_models": {
                "default": resolved_settings.llm_model,
                "weak": resolved_settings.weak_llm_model or resolved_settings.llm_model,
                "strong": resolved_settings.strong_llm_model or resolved_settings.llm_model,
            },
            "llm_endpoint": _llm_endpoint_host(),
            "llm_key_configured": bool(os.getenv("OPENAI_API_KEY", "").strip()),
            "auto_router": "model" if router_model is not None else "rules",
            "history_enabled": store is not None,
        }

    @app.get("/api/mock-scenarios")
    def list_mock_scenarios() -> dict[str, object]:
        return {
            "use_mock_pipeline": resolved_settings.use_mock_pipeline,
            "scenarios": get_mock_scenario_prompts(),
        }

    orchestrators: dict[str, BasePipelineOrchestrator] = {}
    if orchestrator is not None:
        orchestrators["default"] = orchestrator

    router_model = load_router_model(resolved_settings.routing_model_path)
    if router_model is None:
        logger.info("router model not found at %s; auto tier uses deterministic rules",
                    resolved_settings.routing_model_path)

    def _orchestrator_for(model_tier: str) -> BasePipelineOrchestrator:
        tier = model_tier or "default"
        if tier not in orchestrators:
            orchestrators[tier] = create_orchestrator(resolved_settings, model_tier=tier)
        return orchestrators[tier]

    cached_previewer: Optional[Callable[[QueryRequest], UnfilteredSqlPreview]] = None

    @app.get("/api/history", response_model=HistoryListResponse)
    def list_history(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> HistoryListResponse:
        if store is None:
            return HistoryListResponse(enabled=False)
        # Fetch one extra row to answer ``has_more`` without a second COUNT query.
        items = store.list(limit=limit + 1, offset=offset)
        return HistoryListResponse(
            enabled=True, items=items[:limit], has_more=len(items) > limit
        )

    @app.get("/api/history/{record_id}", response_model=HistoryDetail)
    def get_history(record_id: str) -> HistoryDetail:
        detail = store.get(record_id) if store is not None else None
        if detail is None:
            raise HTTPException(status_code=404, detail="history record not found")
        return detail

    @app.delete("/api/history", status_code=204)
    def clear_history() -> Response:
        if store is not None:
            store.clear()
        return Response(status_code=204)

    @app.post("/api/query", response_model=QueryResponse)
    def execute_query(request: QueryRequest) -> QueryResponse:
        try:
            if request.model_tier == "auto":
                weak_response = _orchestrator_for("weak").run(request)
                if router_model is not None:
                    escalate, reason = _auto_route_with_model(
                        request, weak_response, resolved_settings, router_model
                    )
                else:
                    escalate, reason = _auto_should_escalate(
                        request, weak_response, resolved_settings
                    )
                if not escalate:
                    response = weak_response.model_copy(
                        update={"routed_tier": "weak", "route_reason": reason}
                    )
                else:
                    strong_response = _orchestrator_for("strong").run(request)
                    if (
                        strong_response.status == PipelineStatus.SUCCESS
                        or weak_response.status != PipelineStatus.SUCCESS
                    ):
                        response = strong_response.model_copy(
                            update={"routed_tier": "strong", "route_reason": reason}
                        )
                    else:
                        response = weak_response.model_copy(
                            update={
                                "routed_tier": "weak",
                                "route_reason": f"{reason}；强模型失败，回退弱模型",
                            }
                        )
            else:
                response = _orchestrator_for(request.model_tier).run(request)
        except NotImplementedError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        # Recording must never affect the query result: a full disk or a locked
        # database degrades to "this query was not archived", not a 500.
        if store is not None:
            try:
                store.append(request, response)
            except Exception:  # noqa: BLE001 - deliberately broad; see comment above
                logger.warning(
                    "history append failed; response returned unaffected", exc_info=True
                )

        return response

    @app.post("/api/compare/unfiltered-sql", response_model=UnfilteredSqlPreview)
    def compare_unfiltered_sql(request: QueryRequest) -> UnfilteredSqlPreview:
        """Display-only unfiltered SQL preview for side-by-side comparison (NEVER executes SQL)."""
        nonlocal cached_previewer
        if cached_previewer is None:
            try:
                cached_previewer = create_unfiltered_previewer(resolved_settings)
            except ValueError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        return cached_previewer(request)

    return app


app = create_app()
