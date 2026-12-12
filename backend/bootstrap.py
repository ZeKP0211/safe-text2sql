"""Composition root and dependency injection entry point.

All concrete adapter, stage, and orchestrator wiring is centralized here so:
- backend/api/ depends ONLY on backend.contracts, backend.config, and backend.bootstrap.
- backend/orchestrator/ and backend/stages/ stay completely decoupled from concrete SDKs.
- Switching between Mock mode and real providers requires configuration changes only.

Integration Point 1 (C24): ``USE_MOCK_PIPELINE=false`` assembles the real 5-stage
pipeline (SchemaProvider -> SQLGenerator -> SQLValidator -> QueryExecutor ->
ResultPresenter).

Integration Point 2 (C33): the same composition root now also wires ``SQLRepairer``
and passes ``MAX_REPAIR_ATTEMPTS`` through, so the bounded validate -> repair ->
re-validate loop is active in real mode. The orchestrator keeps the hard cap of 2
and creates one ``TraceRecorder`` per request unless a factory is injected.
"""

from __future__ import annotations

from typing import Optional

from backend.adapters.database import SQLiteAdapter
from backend.adapters.history import SqliteHistoryStore
from backend.adapters.llm import OpenAILLMAdapter
from backend.config import AppSettings, SchemaPolicy, get_settings, load_schema_policy
from backend.contracts import (
    BaseDatabaseAdapter,
    BaseHistoryStore,
    BaseLLMAdapter,
    BasePipelineOrchestrator,
    BaseStage,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.repairer import SQLRepairer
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

    provider = resolved.db_provider.strip().lower()
    if provider == "sqlite":
        resolved_policy = policy or _load_policy(resolved)
        return SQLiteAdapter(
            db_path=resolved.db_path,
            policy=resolved_policy,
            default_timeout_seconds=resolved.query_timeout_seconds,
            default_max_rows=resolved.max_rows,
        )

    raise ValueError(
        f"Unsupported db_provider '{resolved.db_provider}'. Expected 'sqlite' or 'stub'."
    )


def create_llm_adapter(settings: Optional[AppSettings] = None) -> BaseLLMAdapter:
    """Create the active BaseLLMAdapter from runtime settings."""
    resolved = settings or get_settings()
    if resolved.use_mock_pipeline or resolved.llm_provider == "stub":
        return StubLLMAdapter(model=resolved.llm_model)

    provider = resolved.llm_provider.strip().lower()
    if provider == "openai":
        return OpenAILLMAdapter(
            model=resolved.llm_model,
            provider=provider,
            enable_thinking=resolved.llm_enable_thinking,
            thinking_effort=resolved.llm_thinking_effort,
        )

    raise ValueError(
        f"Unsupported llm_provider '{resolved.llm_provider}'. Expected 'openai' or 'stub'."
    )


def create_history_store(
    settings: Optional[AppSettings] = None,
) -> BaseHistoryStore:
    """Create the query history store (C30).

    Construction performs no I/O; the SQLite file (and ``data/runtime/``) is created on
    the first write, so importing the app or running pytest never leaves artefacts.
    """
    resolved = settings or get_settings()
    return SqliteHistoryStore(
        db_path=resolved.history_db_path,
        max_records=resolved.history_max_records,
    )


def apply_model_tier(settings: AppSettings, model_tier: str) -> AppSettings:
    """Return a settings copy for the requested weak/strong model tier.

    ``default`` keeps the existing single-model deployment. Empty tier-specific model
    names fall back to ``llm_model`` so the selector never breaks older .env files.
    """
    if model_tier == "weak":
        return settings.model_copy(
            update={
                "llm_model": settings.weak_llm_model or settings.llm_model,
                "llm_enable_thinking": False,
            }
        )
    if model_tier == "strong":
        return settings.model_copy(
            update={
                "llm_model": settings.strong_llm_model or settings.llm_model,
                "llm_enable_thinking": settings.strong_llm_enable_thinking,
            }
        )
    return settings


_GROUP_COUNT_CACHE: dict[tuple[str, str], Optional[int]] = {}


def expected_group_count(settings: AppSettings, question: str) -> Optional[tuple[str, int]]:
    """Resolve '每个部门/产品线/季度' expected row counts through the database adapter.

    Kept in the composition root so the API layer never imports a concrete driver.
    Missing tables (e.g. a BIRD demo DB) simply disable the coverage check.
    """
    rules = (
        ("部门", ("每个部门", "各部门", "所有部门"), "SELECT COUNT(*) FROM departments"),
        (
            "产品线",
            ("每个产品线", "各产品线", "所有产品线"),
            "SELECT COUNT(DISTINCT product_line) FROM sales_records",
        ),
        (
            "季度",
            ("每个季度", "各季度", "所有季度"),
            "SELECT COUNT(DISTINCT quarter) FROM sales_records",
        ),
    )
    for label, needles, sql in rules:
        if not any(needle in question for needle in needles):
            continue
        key = (str(settings.db_path), sql)
        if key not in _GROUP_COUNT_CACHE:
            adapter = None
            try:
                adapter = create_database_adapter(settings)
                result = adapter.execute_readonly(sql, max_rows=1, timeout_seconds=2.0)
                _GROUP_COUNT_CACHE[key] = (
                    int(next(iter(result.rows[0].values()))) if result.rows else None
                )
            except Exception:
                _GROUP_COUNT_CACHE[key] = None
            finally:
                if adapter is not None and hasattr(adapter, "close"):
                    try:
                        adapter.close()
                    except Exception:
                        pass
        count = _GROUP_COUNT_CACHE[key]
        if count is not None:
            return label, count
    return None


def create_orchestrator(
    settings: Optional[AppSettings] = None,
    *,
    model_tier: str = "default",
    db_adapter: Optional[BaseDatabaseAdapter] = None,
    llm_adapter: Optional[BaseLLMAdapter] = None,
    policy: Optional[SchemaPolicy] = None,
    sql_repairer: Optional[BaseStage] = None,
) -> BasePipelineOrchestrator:
    """Resolve the active pipeline orchestrator (Mock stub vs real A+B+C pipeline)."""
    resolved = apply_model_tier(settings or get_settings(), model_tier)
    if resolved.use_mock_pipeline:
        return StubPipelineOrchestrator()

    resolved_policy = policy or _load_policy(resolved)
    resolved_db = db_adapter or create_database_adapter(resolved, policy=resolved_policy)
    resolved_llm = llm_adapter or create_llm_adapter(resolved)
    resolved_repairer = sql_repairer if sql_repairer is not None else SQLRepairer(resolved_llm)

    return PipelineOrchestrator(
        schema_provider=SchemaProvider(resolved_db, resolved_policy),
        sql_generator=SQLGenerator(resolved_llm),
        sql_validator=SQLValidator(resolved_policy),
        query_executor=QueryExecutor(
            resolved_db,
            default_max_rows=resolved.max_rows,
            default_timeout_seconds=resolved.query_timeout_seconds,
        ),
        result_presenter=ResultPresenter(),
        sql_repairer=resolved_repairer,
        max_repair_attempts=resolved.max_repair_attempts,
    )


def get_mock_scenario_prompts() -> dict[str, str]:
    """Return the deterministic Phase 0 mock scenario prompts."""
    return dict(MOCK_SCENARIO_PROMPTS)
