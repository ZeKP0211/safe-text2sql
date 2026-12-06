"""Abstract base classes (DIP boundaries) for stages, adapters, and orchestrators.

Phase 0 frozen contract:
- Core pipeline stages and orchestrator depend ONLY on these abstractions.
- Concrete SDKs (OpenAI, SQLite, PostgreSQL) live strictly under backend/adapters/.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

from backend.contracts.errors import StructuredError
from backend.contracts.models import (
    ExecutionResult,
    LLMResponse,
    QueryContext,
    QueryRequest,
    QueryResponse,
    SchemaMetadata,
    StageName,
    StageResult,
    StageStatus,
    TraceEvent,
)


class BaseStage(ABC):
    """Abstract contract for each of the 6 independent pipeline stages."""

    @property
    @abstractmethod
    def name(self) -> StageName:
        """Canonical stage identifier."""

    @abstractmethod
    def run(self, context: QueryContext) -> StageResult:
        """Execute this stage, mutating context outputs and returning StageResult."""


class BaseLLMAdapter(ABC):
    """Abstract contract isolating LLM vendors / OpenAI-compatible providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider identifier, e.g. 'openai', 'deepseek', 'stub'."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model identifier, e.g. 'gpt-4o-mini', 'stub-llm'."""

    @abstractmethod
    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        """Send prompts to the underlying model and return text + token usage."""


class BaseDatabaseAdapter(ABC):
    """Abstract contract isolating database engines and security controls."""

    @property
    @abstractmethod
    def dialect(self) -> str:
        """SQL dialect identifier, e.g. 'sqlite' or 'postgres'."""

    @abstractmethod
    def get_schema(
        self,
        allowed_tables: Optional[list[str]] = None,
        allowed_columns: Optional[dict[str, list[str]]] = None,
    ) -> SchemaMetadata:
        """Inspect and return whitelisted tables, columns, and foreign keys."""

    @abstractmethod
    def explain(self, sql: str) -> list[str]:
        """Return database execution plan lines (e.g. EXPLAIN QUERY PLAN)."""

    @abstractmethod
    def execute_readonly(
        self,
        sql: str,
        *,
        max_rows: int = 100,
        timeout_seconds: float = 5.0,
    ) -> ExecutionResult:
        """Execute a validated SELECT query under strict read-only and timeout limits."""


class BasePipelineOrchestrator(ABC):
    """Abstract contract for real and stub pipeline orchestrators."""

    @abstractmethod
    def run(self, request: QueryRequest) -> QueryResponse:
        """Execute the full Text-to-SQL pipeline and return QueryResponse with Trace."""


class BaseTraceRecorder(ABC):
    """Abstract contract for recording per-stage execution traces."""

    @abstractmethod
    def start_stage(
        self,
        trace_id: str,
        stage: StageName,
        *,
        attempt: int = 0,
        input_summary: str = "",
    ) -> int:
        """Mark stage start and return its 1-based step_index handle."""

    @abstractmethod
    def end_stage(
        self,
        step_index: int,
        *,
        status: StageStatus,
        output_summary: str = "",
        error: Optional[StructuredError] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> TraceEvent:
        """Finalize the stage span, record status/error/duration_ms, and return TraceEvent."""

    @abstractmethod
    def get_events(self) -> list[TraceEvent]:
        """Return all recorded TraceEvent entries in execution order."""
