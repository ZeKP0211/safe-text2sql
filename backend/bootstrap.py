"""Composition root and dependency injection entry point.

All concrete adapter/stage/orchestrator wiring is centralized here so:
- backend/api/ depends ONLY on backend.contracts, backend.config, and backend.bootstrap.
- backend/orchestrator/ and backend/stages/ stay completely decoupled from concrete SDKs.
- Switching between Mock mode and real providers requires configuration changes only.

Integration Point 1 (C24): ``USE_MOCK_PIPELINE=false`` now assembles the real
5-stage pipeline (SchemaProvider -> SQLGenerator -> SQLValidator -> QueryExecutor
-> ResultPresenter). Repair loop and TraceRecorder are wired at Integration Point 2.
"""

from __future__ import annotations

from typing import Optional

from backend.adapters.database import SQLiteAdapter
from backend.adapters.llm import OpenAILLMAdapter
from backend.config import AppSettings, SchemaPolicy, get_settings, load_schema_policy
from backend.contracts import (
    BaseDatabaseAdapter,
    BaseLLMAdapter,
    BasePipelineOrchestrator,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.stubs import (
    MOCK_SCENARIO_PROMPTS,
    StubDatabaseAdapter,
    StubLLMAdapter,
    StubPipelineOrchestrator,
)


def _load_policy(settings: AppSettings) -> SchemaPolicy:
    """Load the declarative whitelist/blacklist policy referenced by runtime settings."""
    return load_schema_policy(settings.schema_policy_path)


def create_database_adapter(
    settings: Optional[AppSettings] = None,
    *,
    policy: Optional[SchemaPolicy] = None,
) -> BaseDatabaseAdapter:
    """Create the active BaseDatabaseAdapter from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline or resolved.db_provider == "stub":
        return StubDatabaseAdapter(db_path=resolved.db_path)
    if resolved.db_provider != "sqlite":
        raise NotImplementedError(
            f"Database provider '{resolved.db_provider}' is not wired yet. "
            "Supported: 'sqlite' (real) and 'stub' (mock)."
        )
    return SQLiteAdapter(
        resolved.db_path,
        policy=policy if policy is not None else _load_policy(resolved),
        default_max_rows=resolved.max_rows,
        default_timeout_seconds=resolved.query_timeout_seconds,
    )


def create_llm_adapter(settings: Optional[AppSettings] = None) -> BaseLLMAdapter:
    """Create the active BaseLLMAdapter from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline or resolved.llm_provider == "stub":
        return StubLLMAdapter(model=resolved.llm_model)
    if resolved.llm_provider == "openai":
        # API key / base URL are read from OPENAI_API_KEY / OPENAI_BASE_URL by the adapter.
        return OpenAILLMAdapter(model=resolved.llm_model)
    raise NotImplementedError(
        f"LLM provider '{resolved.llm_provider}' is not wired yet. "
        "Supported: 'openai' (real) and 'stub' (mock)."
    )


def create_orchestrator(
    settings: Optional[AppSettings] = None,
    *,
    db_adapter: Optional[BaseDatabaseAdapter] = None,
    llm_adapter: Optional[BaseLLMAdapter] = None,
    policy: Optional[SchemaPolicy] = None,
) -> BasePipelineOrchestrator:
    """Resolve the active pipeline orchestrator from runtime settings.

    Optional adapter/policy injection keeps integration tests hermetic (deterministic
    StubLLM responses) without changing production wiring.
    """
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline and db_adapter is None and llm_adapter is None:
        return StubPipelineOrchestrator()

    resolved_policy = policy if policy is not None else _load_policy(resolved)
    database_adapter = db_adapter or create_database_adapter(resolved, policy=resolved_policy)
    model_adapter = llm_adapter or create_llm_adapter(resolved)

    return PipelineOrchestrator(
        schema_provider=SchemaProvider(database_adapter, resolved_policy),
        sql_generator=SQLGenerator(model_adapter),
        sql_validator=SQLValidator(resolved_policy),
        query_executor=QueryExecutor(
            database_adapter,
            default_max_rows=resolved.max_rows,
            default_timeout_seconds=resolved.query_timeout_seconds,
        ),
        result_presenter=ResultPresenter(),
        # Integration Point 1 only: no-repair linear pipeline. The bounded feedback
        # loop (SQLRepairer -> SQLValidator) is enabled at Integration Point 2.
        max_repair_attempts=0,
    )


def get_mock_scenario_prompts() -> dict[str, str]:
    """Return the deterministic Phase 0 mock scenario prompts."""
    return dict(MOCK_SCENARIO_PROMPTS)
