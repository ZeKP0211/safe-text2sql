"""FastAPI application entry point (Phase 0 baseline with USE_MOCK_PIPELINE switch).

Run locally after installing backend/requirements.txt:
    uvicorn backend.api.main:app --reload --port 8000

Switch modes via environment variable:
    USE_MOCK_PIPELINE=true   (default in Phase 0/1: serves 4 deterministic Stub scenarios)
    USE_MOCK_PIPELINE=false  (integration point 1+: routes to real PipelineOrchestrator)
"""

from __future__ import annotations

import os
from typing import Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from backend.bootstrap import create_orchestrator, get_mock_scenario_prompts
from backend.config import AppSettings, get_settings
from backend.contracts import BasePipelineOrchestrator, QueryRequest, QueryResponse

DEFAULT_LLM_ENDPOINT = "https://api.openai.com/v1"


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
) -> FastAPI:
    """FastAPI app factory supporting clean dependency injection in tests."""
    resolved_settings = settings or get_settings()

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
        }

    @app.get("/api/mock-scenarios")
    def list_mock_scenarios() -> dict[str, object]:
        return {
            "use_mock_pipeline": resolved_settings.use_mock_pipeline,
            "scenarios": get_mock_scenario_prompts(),
        }

    cached_orchestrator: Optional[BasePipelineOrchestrator] = orchestrator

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
        return cached_orchestrator.run(request)

    return app


app = create_app()
