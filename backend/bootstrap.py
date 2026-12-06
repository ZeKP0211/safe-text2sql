"""Composition root and dependency injection entry point (Phase 0 frozen boundary).

All concrete adapter/stage/orchestrator wiring is centralized here so:
- backend/api/ depends ONLY on backend.contracts, backend.config, and backend.bootstrap.
- backend/orchestrator/ and backend/stages/ stay completely decoupled from concrete SDKs.
- Switching between Mock mode and real providers requires configuration changes only.
"""

from __future__ import annotations

from typing import Optional

from backend.config import AppSettings, get_settings
from backend.contracts import (
    BaseDatabaseAdapter,
    BaseLLMAdapter,
    BasePipelineOrchestrator,
)
from backend.stubs import (
    MOCK_SCENARIO_PROMPTS,
    StubDatabaseAdapter,
    StubLLMAdapter,
    StubPipelineOrchestrator,
)


def create_database_adapter(
    settings: Optional[AppSettings] = None,
) -> BaseDatabaseAdapter:
    """Create the active BaseDatabaseAdapter from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline or resolved.db_provider == "stub":
        return StubDatabaseAdapter(db_path=resolved.db_path)
    raise NotImplementedError(
        f"Real database adapter for provider '{resolved.db_provider}' is wired in Phase 1+. "
        "Set USE_MOCK_PIPELINE=true for mock development mode."
    )


def create_llm_adapter(settings: Optional[AppSettings] = None) -> BaseLLMAdapter:
    """Create the active BaseLLMAdapter from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline or resolved.llm_provider == "stub":
        return StubLLMAdapter(model=resolved.llm_model)
    raise NotImplementedError(
        f"Real LLM adapter for provider '{resolved.llm_provider}' is wired in Phase 1+. "
        "Set USE_MOCK_PIPELINE=true for mock development mode."
    )


def create_orchestrator(
    settings: Optional[AppSettings] = None,
) -> BasePipelineOrchestrator:
    """Resolve the active pipeline orchestrator from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline:
        return StubPipelineOrchestrator()
    raise NotImplementedError(
        "Real PipelineOrchestrator is wired at Integration Point 1 (end of Week 2). "
        "Set USE_MOCK_PIPELINE=true for mock development mode."
    )


def get_mock_scenario_prompts() -> dict[str, str]:
    """Return the deterministic Phase 0 mock scenario prompts."""
    return dict(MOCK_SCENARIO_PROMPTS)
