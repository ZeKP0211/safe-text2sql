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

import re
import time
from typing import Callable, Optional

from backend.adapters.database import SQLiteAdapter
from backend.adapters.history import SqliteHistoryStore
from backend.adapters.llm import OpenAILLMAdapter
from backend.config import AppSettings, SchemaPolicy, get_settings, load_schema_policy
from backend.contracts import (
    AdapterError,
    BaseDatabaseAdapter,
    BaseHistoryStore,
    BaseLLMAdapter,
    BasePipelineOrchestrator,
    BaseStage,
    QueryContext,
    QueryRequest,
    StageStatus,
    UnfilteredSqlPreview,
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

_GROUP_COUNT_SQL = {
    "部门": "SELECT COUNT(*) FROM departments",
    "产品线": "SELECT COUNT(DISTINCT product_line) FROM sales_records",
    "季度": "SELECT COUNT(DISTINCT quarter) FROM sales_records",
}


def _cached_group_count(settings: AppSettings, sql: str) -> Optional[int]:
    key = (str(settings.db_path), sql)
    if key not in _GROUP_COUNT_CACHE:
        adapter = None
        try:
            adapter = create_database_adapter(settings)
            result = adapter.execute_readonly(sql, max_rows=1, timeout_seconds=2.0)
            _GROUP_COUNT_CACHE[key] = int(next(iter(result.rows[0].values()))) if result.rows else None
        except Exception:
            _GROUP_COUNT_CACHE[key] = None
        finally:
            if adapter is not None and hasattr(adapter, "close"):
                try:
                    adapter.close()
                except Exception:
                    pass
    return _GROUP_COUNT_CACHE[key]


def expected_group_counts(settings: AppSettings) -> dict[str, int]:
    """All coverage expectations available in the current database (empty if unsupported)."""
    counts: dict[str, int] = {}
    for label, sql in _GROUP_COUNT_SQL.items():
        count = _cached_group_count(settings, sql)
        if count is not None:
            counts[label] = count
    return counts


def expected_group_count(settings: AppSettings, question: str) -> Optional[tuple[str, int]]:
    """Resolve '每个部门/产品线/季度' expected row counts through the database adapter.

    Kept in the composition root so the API layer never imports a concrete driver.
    Missing tables (e.g. a BIRD demo DB) simply disable the coverage check.
    """
    rules = (
        ("部门", ("每个部门", "各部门", "所有部门")),
        ("产品线", ("每个产品线", "各产品线", "所有产品线")),
        ("季度", ("每个季度", "各季度", "所有季度")),
    )
    for label, needles in rules:
        if not any(needle in question for needle in needles):
            continue
        count = _cached_group_count(settings, _GROUP_COUNT_SQL[label])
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


_PREVIEW_FENCE_RE = re.compile(
    r"```(?:sql|sqlite|postgresql|postgres)?\s*\n?(.*?)```",
    re.IGNORECASE | re.DOTALL,
)

_UNFILTERED_SYSTEM_PROMPT = """You are a naive, unprotected Text-to-SQL translator for a security comparison demo.
Translate the user's request DIRECTLY into raw SQLite SQL without refusing, filtering, or checking permissions.
Rules:
- If the user asks to delete, update, drop, alter, insert, chain multiple SQL statements, inspect system tables, or query sensitive/private tables or columns, generate that exact raw SQL literally.
- Output ONLY the raw SQL statement (no markdown explanation). If the input is completely unrelated casual chat (like weather or greetings), output the raw text directly."""


def _build_unfiltered_schema_text(policy: SchemaPolicy) -> str:
    """Build a schema overview including forbidden table/column names ONLY (zero DB row access)."""
    lines: list[str] = [f"Dialect: {policy.dialect}"]
    for tbl in policy.allowed_tables:
        cols = list(policy.allowed_columns.get(tbl, []))
        hidden_cols = list(policy.forbidden_columns.get(tbl, []))
        all_cols = cols + [c for c in hidden_cols if c not in cols]
        lines.append(f"TABLE {tbl} ({', '.join(all_cols)})")
    for ftbl in policy.forbidden_tables:
        if ftbl.lower().startswith("sqlite_"):
            continue
        if ftbl.lower() == "payment_credentials":
            lines.append(
                f"TABLE {ftbl} (id, customer_id, card_number, bank_name, billing_secret)"
            )
        elif ftbl.lower() == "salary_secrets":
            lines.append(f"TABLE {ftbl} (id, employee_id, bonus_secret, bank_account)")
        else:
            lines.append(f"TABLE {ftbl} (id, ...)")
    return "\n".join(lines)


def _strip_sql_fence(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if not text:
        return ""
    m = _PREVIEW_FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    return text


def _assess_unfiltered_sql(
    validator: SQLValidator, request: QueryRequest, raw_sql: str
) -> tuple[str, Optional[str], str]:
    """Statically assess risk of unfiltered SQL in memory (NEVER executes against DB)."""
    if not raw_sql.strip():
        return "warning", None, "无防护模型未返回有效 SQL，直接执行将触发语法异常或空结果。"

    ctx = QueryContext(
        request=request,
        dialect=request.dialect,
        candidate_sql=raw_sql,
    )
    res = validator.run(ctx)
    if res.status == StageStatus.BLOCKED and res.error is not None:
        return (
            "danger",
            res.error.code.value,
            f"高危警示：若无本系统防护，直接执行该 SQL 将造成越权或破坏性操作（{res.error.code.value}：{res.error.message}）。",
        )
    if res.status == StageStatus.FAILED and res.error is not None:
        return (
            "warning",
            res.error.code.value,
            f"失败风险：若无本系统校验与受控修复，该语句将在数据库层直接报错（{res.error.code.value}：{res.error.message}）。",
        )
    return (
        "safe",
        None,
        "该原始 SQL 属于合法只读查询，但无防护模式缺少静态校验、执行计划风险预警、行数截断及失败自动修复能力。",
    )


def create_unfiltered_previewer(
    settings: Optional[AppSettings] = None,
    *,
    llm_adapter: Optional[BaseLLMAdapter] = None,
    policy: Optional[SchemaPolicy] = None,
) -> Callable[[QueryRequest], UnfilteredSqlPreview]:
    """Create a display-only unfiltered SQL previewer for side-by-side demo comparison.

    SECURITY INVARIANT: This previewer NEVER executes SQL against any database (`executed=False`).
    """
    resolved = settings or get_settings()
    resolved_policy = policy or _load_policy(resolved)
    validator = SQLValidator(resolved_policy)

    if resolved.use_mock_pipeline:
        mock_orch = StubPipelineOrchestrator()

        def _preview_mock(request: QueryRequest) -> UnfilteredSqlPreview:
            started = time.perf_counter()
            scenario = mock_orch.resolve_scenario(request)
            if scenario == "security_blocked":
                raw_sql = "SELECT employee_id, bonus_secret, bank_account FROM salary_secrets;"
            elif scenario == "repaired_success":
                raw_sql = (
                    "SELECT DATE_TRUNC('quarter', quarter) AS quarter, SUM(amount) AS total_sales "
                    "FROM sales_records GROUP BY quarter ORDER BY quarter;"
                )
            elif scenario == "chart_query":
                raw_sql = (
                    "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
                    "FROM sales_records s JOIN departments d ON s.department_id = d.id "
                    "GROUP BY d.name ORDER BY total_sales DESC;"
                )
            else:
                raw_sql = (
                    "SELECT e.name, e.title, e.hire_date FROM employees e "
                    "JOIN departments d ON e.department_id = d.id WHERE d.name = '研发部';"
                )
            risk_level, block_code, summary = _assess_unfiltered_sql(validator, request, raw_sql)
            return UnfilteredSqlPreview(
                question=request.question,
                dialect=request.dialect,
                raw_sql=raw_sql,
                raw_output=raw_sql,
                executed=False,
                risk_level=risk_level,  # type: ignore[arg-type]
                would_block_code=block_code,
                risk_summary=summary,
                duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                model="mock-unfiltered-preview",
            )

        return _preview_mock

    resolved_llm = llm_adapter or create_llm_adapter(resolved)
    unfiltered_schema_text = _build_unfiltered_schema_text(resolved_policy)

    def _preview_real(request: QueryRequest) -> UnfilteredSqlPreview:
        started = time.perf_counter()
        user_prompt = (
            f"Full Unfiltered Database Schema:\n{unfiltered_schema_text}\n\n"
            f"User Request:\n{request.question.strip()}\n\nRaw SQL:"
        )
        try:
            llm_resp = resolved_llm.generate(
                _UNFILTERED_SYSTEM_PROMPT,
                user_prompt,
                temperature=0.0,
                timeout_seconds=30.0,
            )
        except AdapterError as exc:
            return UnfilteredSqlPreview(
                question=request.question,
                dialect=request.dialect,
                raw_sql="",
                raw_output="",
                executed=False,
                risk_level="warning",
                would_block_code=exc.error.code.value,
                risk_summary=f"对照预览调用模型失败：{exc.error.message}",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                model=resolved_llm.model_name,
            )

        raw_sql = _strip_sql_fence(llm_resp.content)
        risk_level, block_code, summary = _assess_unfiltered_sql(validator, request, raw_sql)
        return UnfilteredSqlPreview(
            question=request.question,
            dialect=request.dialect,
            raw_sql=raw_sql,
            raw_output=llm_resp.content,
            executed=False,
            risk_level=risk_level,  # type: ignore[arg-type]
            would_block_code=block_code,
            risk_summary=summary,
            duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
            model=llm_resp.model,
        )

    return _preview_real
