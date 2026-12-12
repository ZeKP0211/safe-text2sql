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
from typing import Callable, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware

from backend.bootstrap import (
    create_history_store,
    create_orchestrator,
    create_unfiltered_previewer,
    get_mock_scenario_prompts,
)
from backend.config import AppSettings, get_settings
from backend.contracts import (
    BaseHistoryStore,
    BasePipelineOrchestrator,
    HistoryDetail,
    HistoryListResponse,
    QueryRequest,
    QueryResponse,
    UnfilteredSqlPreview,
)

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
            "llm_endpoint": _llm_endpoint_host(),
            "llm_key_configured": bool(os.getenv("OPENAI_API_KEY", "").strip()),
            "history_enabled": store is not None,
        }

    @app.get("/api/mock-scenarios")
    def list_mock_scenarios() -> dict[str, object]:
        return {
            "use_mock_pipeline": resolved_settings.use_mock_pipeline,
            "scenarios": get_mock_scenario_prompts(),
        }

    cached_orchestrator: Optional[BasePipelineOrchestrator] = orchestrator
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
        nonlocal cached_orchestrator
        if cached_orchestrator is None:
            try:
                cached_orchestrator = create_orchestrator(resolved_settings)
            except NotImplementedError as exc:
                raise HTTPException(status_code=501, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc

        response = cached_orchestrator.run(request)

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
