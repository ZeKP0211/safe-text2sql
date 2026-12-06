"""FastAPI application entry point (Phase 0 baseline with USE_MOCK_PIPELINE switch).

Run locally after installing backend/requirements.txt:
    uvicorn backend.api.main:app --reload --port 8000

Switch modes via environment variable:
    USE_MOCK_PIPELINE=true   (default in Phase 0/1: serves 4 deterministic Stub scenarios)
    USE_MOCK_PIPELINE=false  (integration point 1+: routes to real PipelineOrchestrator)
"""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from backend.config import AppSettings, get_settings
from backend.contracts import BasePipelineOrchestrator, QueryRequest, QueryResponse
from backend.stubs import MOCK_SCENARIO_PROMPTS, StubPipelineOrchestrator


def create_orchestrator(settings: AppSettings) -> BasePipelineOrchestrator:
    """Resolve the active pipeline orchestrator from runtime settings."""
    if settings.use_mock_pipeline:
        return StubPipelineOrchestrator()
    raise NotImplementedError(
        "Real PipelineOrchestrator is wired at Integration Point 1 (end of Phase 2). "
        "Set USE_MOCK_PIPELINE=true for mock development mode."
    )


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

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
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
        }

    @app.get("/api/mock-scenarios")
    def list_mock_scenarios() -> dict[str, object]:
        return {
            "use_mock_pipeline": resolved_settings.use_mock_pipeline,
            "scenarios": MOCK_SCENARIO_PROMPTS,
        }

    @app.post("/api/query", response_model=QueryResponse)
    def execute_query(request: QueryRequest) -> QueryResponse:
        try:
            active_orchestrator = orchestrator or create_orchestrator(resolved_settings)
        except NotImplementedError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return active_orchestrator.run(request)

    return app


app = create_app()
