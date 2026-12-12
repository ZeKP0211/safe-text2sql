"""Core Pydantic data contracts for the Safe Text-to-SQL pipeline.

Phase 0 frozen contract:
- QueryRequest / QueryResponse define the HTTP API boundary.
- QueryContext / StageResult / TraceEvent define the internal pipeline boundary.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from backend.contracts.errors import ErrorCode, StructuredError


class StageName(str, Enum):
    """Canonical identifiers for the 6 pipeline stages."""

    SCHEMA_PROVIDER = "schema_provider"
    SQL_GENERATOR = "sql_generator"
    SQL_VALIDATOR = "sql_validator"
    QUERY_EXECUTOR = "query_executor"
    SQL_REPAIRER = "sql_repairer"
    RESULT_PRESENTER = "result_presenter"


class StageStatus(str, Enum):
    """Execution outcome of an individual pipeline stage."""

    SUCCESS = "success"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class PipelineStatus(str, Enum):
    """Final outcome of a full pipeline query request."""

    SUCCESS = "success"
    BLOCKED = "blocked"
    FAILED = "failed"


class ChartType(str, Enum):
    """Supported frontend presentation / ECharts modes."""

    TABLE = "table"
    BAR = "bar"
    LINE = "line"
    PIE = "pie"


class ColumnSchema(BaseModel):
    """Column-level metadata exposed to SQLGenerator and SQLValidator."""

    name: str
    data_type: str
    nullable: bool = True
    is_primary_key: bool = False
    description: str = ""


class ForeignKeySchema(BaseModel):
    """Foreign key relationship between two whitelisted tables."""

    column: str
    ref_table: str
    ref_column: str


class TableSchema(BaseModel):
    """Whitelisted table schema descriptor."""

    name: str
    description: str = ""
    columns: list[ColumnSchema] = Field(default_factory=list)
    foreign_keys: list[ForeignKeySchema] = Field(default_factory=list)


class SchemaMetadata(BaseModel):
    """Database metadata snapshot filtered by schema access policy."""

    dialect: str = "sqlite"
    tables: list[TableSchema] = Field(default_factory=list)
    allowed_tables: list[str] = Field(default_factory=list)
    allowed_columns: dict[str, list[str]] = Field(default_factory=dict)

    def to_prompt_text(self) -> str:
        """Render concise DDL-like schema context for LLM prompts."""
        lines: list[str] = [f"Dialect: {self.dialect}"]
        for table in self.tables:
            col_defs = ", ".join(
                f"{col.name} {col.data_type}"
                + (" PK" if col.is_primary_key else "")
                for col in table.columns
            )
            desc = f" -- {table.description}" if table.description else ""
            lines.append(f"TABLE {table.name} ({col_defs}){desc}")
            for fk in table.foreign_keys:
                lines.append(
                    f"  FK {table.name}.{fk.column} -> {fk.ref_table}.{fk.ref_column}"
                )
        return "\n".join(lines)


class TokenUsage(BaseModel):
    """LLM token accounting across generation and repair calls."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class LLMResponse(BaseModel):
    """Standardized response returned by BaseLLMAdapter implementations."""

    content: str
    model: str
    provider: str
    latency_ms: float = 0.0
    usage: TokenUsage = Field(default_factory=TokenUsage)


class RiskWarning(BaseModel):
    """Heuristic execution plan or cost warning attached to a query."""

    code: str
    severity: Literal["low", "medium", "high"] = "medium"
    message: str
    detail: Optional[str] = None


class ExecutionResult(BaseModel):
    """Read-only SQL execution payload returned by QueryExecutor / BaseDatabaseAdapter."""

    columns: list[str] = Field(default_factory=list)
    column_types: dict[str, str] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    explain_plan: list[str] = Field(default_factory=list)
    risk_warnings: list[RiskWarning] = Field(default_factory=list)


class ChartConfig(BaseModel):
    """Chart recommendation and ECharts option payload produced by ResultPresenter."""

    chart_type: ChartType = ChartType.TABLE
    title: str = ""
    echarts_option: Optional[dict[str, Any]] = None
    reason: str = ""


class PresentationResult(BaseModel):
    """Frontend-ready normalized table + optional chart configuration."""

    columns: list[str] = Field(default_factory=list)
    column_types: dict[str, str] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    recommended_chart: ChartType = ChartType.TABLE
    chart_config: Optional[ChartConfig] = None


class RepairRecord(BaseModel):
    """Before/after audit trail for each controlled SQL repair attempt."""

    attempt: int = Field(..., ge=1)
    failed_sql: str
    error_code: ErrorCode
    error_message: str
    repaired_sql: str


class TraceEvent(BaseModel):
    """Structured per-stage execution event recorded by TraceRecorder."""

    trace_id: str
    step_index: int = Field(..., ge=1)
    stage: StageName
    status: StageStatus
    attempt: int = Field(default=0, ge=0)
    started_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    duration_ms: float = Field(default=0.0, ge=0.0)
    input_summary: str = ""
    output_summary: str = ""
    error: Optional[StructuredError] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class StageResult(BaseModel):
    """Return value of BaseStage.run(context)."""

    stage: StageName
    status: StageStatus
    output_summary: str = ""
    error: Optional[StructuredError] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class QueryRequest(BaseModel):
    """Incoming HTTP request contract for POST /api/query."""

    question: str = Field(..., min_length=1, max_length=1000)
    dialect: str = "sqlite"
    max_rows: int = Field(default=100, ge=1, le=1000)
    preferred_chart: Optional[ChartType] = None
    model_tier: Literal["default", "weak", "strong", "auto"] = Field(
        default="default",
        description=(
            "Model tier for the real pipeline: default | weak | strong | auto. "
            "auto runs weak first, then escalates to strong when coverage/shape checks fail."
        ),
    )
    mock_scenario: Optional[str] = Field(
        default=None,
        description=(
            "Optional deterministic scenario selector when USE_MOCK_PIPELINE=true: "
            "normal_query | chart_query | security_blocked | repaired_success"
        ),
    )


class QueryContext(BaseModel):
    """Mutable pipeline state passed through stages by PipelineOrchestrator."""

    trace_id: str = Field(default_factory=lambda: f"tr_{uuid4().hex[:12]}")
    request: QueryRequest
    dialect: str = "sqlite"
    schema_metadata: Optional[SchemaMetadata] = None
    candidate_sql: Optional[str] = None
    validated_sql: Optional[str] = None
    execution_result: Optional[ExecutionResult] = None
    presentation: Optional[PresentationResult] = None
    repair_count: int = Field(default=0, ge=0)
    max_repair_attempts: int = Field(default=2, ge=0, le=5)
    repair_history: list[RepairRecord] = Field(default_factory=list)
    last_error: Optional[StructuredError] = None
    risk_warnings: list[RiskWarning] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    trace_events: list[TraceEvent] = Field(default_factory=list)


class QueryResponse(BaseModel):
    """Outgoing HTTP response contract for POST /api/query."""

    trace_id: str
    status: PipelineStatus
    question: str
    dialect: str
    sql: Optional[str] = None
    data: Optional[PresentationResult] = None
    error: Optional[StructuredError] = None
    risk_warnings: list[RiskWarning] = Field(default_factory=list)
    repair_count: int = 0
    repair_history: list[RepairRecord] = Field(default_factory=list)
    total_duration_ms: float = 0.0
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    trace: list[TraceEvent] = Field(default_factory=list)
    # Set only for model_tier="auto": which tier actually answered and why.
    routed_tier: Optional[Literal["weak", "strong"]] = None
    route_reason: Optional[str] = None


class UnfilteredSqlPreview(BaseModel):
    """Display-only preview of raw LLM SQL generated without security filtering (NEVER executed)."""

    question: str
    dialect: str = "sqlite"
    raw_sql: str = ""
    raw_output: str = ""
    executed: bool = False
    risk_level: Literal["danger", "warning", "safe"] = "safe"
    would_block_code: Optional[str] = None
    risk_summary: str = ""
    duration_ms: float = 0.0
    model: str = ""
