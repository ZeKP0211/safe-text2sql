"""Error codes, classification rules, and structured error contracts.

Phase 0 frozen contract:
- Security violations and execution limits MUST NOT trigger SQLRepairer.
- Only explicitly repairable errors may enter the bounded feedback loop (<= 2 attempts).
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, computed_field


class ErrorCategory(str, Enum):
    """High-level error taxonomy used by PipelineOrchestrator for control flow."""

    REPAIRABLE = "repairable"
    SECURITY_VIOLATION = "security_violation"
    EXECUTION_LIMIT = "execution_limit"
    SYSTEM_ERROR = "system_error"


class ErrorCode(str, Enum):
    """Frozen error codes shared across all pipeline stages, API, and frontend."""

    # --- Repairable errors (eligible for SQLRepairer, max 2 attempts) ---
    SQL_SYNTAX_ERROR = "SQL_SYNTAX_ERROR"
    UNKNOWN_COLUMN = "UNKNOWN_COLUMN"
    UNKNOWN_TABLE = "UNKNOWN_TABLE"
    DIALECT_INCOMPATIBLE = "DIALECT_INCOMPATIBLE"
    RUNTIME_QUERY_ERROR = "RUNTIME_QUERY_ERROR"

    # --- Security violations (hard reject, never repair) ---
    NON_SELECT_STATEMENT = "NON_SELECT_STATEMENT"
    MULTI_STATEMENT_INJECTION = "MULTI_STATEMENT_INJECTION"
    FORBIDDEN_TABLE_ACCESS = "FORBIDDEN_TABLE_ACCESS"
    FORBIDDEN_COLUMN_ACCESS = "FORBIDDEN_COLUMN_ACCESS"
    SYSTEM_CATALOG_ACCESS = "SYSTEM_CATALOG_ACCESS"
    DANGEROUS_SQL_SYNTAX = "DANGEROUS_SQL_SYNTAX"
    AUTHORIZER_DENIED = "AUTHORIZER_DENIED"

    # --- Runtime resource protection (hard reject, never repair) ---
    QUERY_TIMEOUT = "QUERY_TIMEOUT"

    # --- System / orchestration errors (non-repairable) ---
    MAX_REPAIR_EXCEEDED = "MAX_REPAIR_EXCEEDED"
    LLM_ERROR = "LLM_ERROR"
    DATABASE_ERROR = "DATABASE_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    @property
    def category(self) -> ErrorCategory:
        return ERROR_CATEGORY_MAP[self]

    @property
    def is_repairable(self) -> bool:
        return self.category == ErrorCategory.REPAIRABLE

    @property
    def is_security_violation(self) -> bool:
        return self.category == ErrorCategory.SECURITY_VIOLATION


ERROR_CATEGORY_MAP: dict[ErrorCode, ErrorCategory] = {
    # Repairable
    ErrorCode.SQL_SYNTAX_ERROR: ErrorCategory.REPAIRABLE,
    ErrorCode.UNKNOWN_COLUMN: ErrorCategory.REPAIRABLE,
    ErrorCode.UNKNOWN_TABLE: ErrorCategory.REPAIRABLE,
    ErrorCode.DIALECT_INCOMPATIBLE: ErrorCategory.REPAIRABLE,
    ErrorCode.RUNTIME_QUERY_ERROR: ErrorCategory.REPAIRABLE,
    # Security violations
    ErrorCode.NON_SELECT_STATEMENT: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.MULTI_STATEMENT_INJECTION: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.FORBIDDEN_TABLE_ACCESS: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.FORBIDDEN_COLUMN_ACCESS: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.SYSTEM_CATALOG_ACCESS: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.DANGEROUS_SQL_SYNTAX: ErrorCategory.SECURITY_VIOLATION,
    ErrorCode.AUTHORIZER_DENIED: ErrorCategory.SECURITY_VIOLATION,
    # Resource limit
    ErrorCode.QUERY_TIMEOUT: ErrorCategory.EXECUTION_LIMIT,
    # System errors
    ErrorCode.MAX_REPAIR_EXCEEDED: ErrorCategory.SYSTEM_ERROR,
    ErrorCode.LLM_ERROR: ErrorCategory.SYSTEM_ERROR,
    ErrorCode.DATABASE_ERROR: ErrorCategory.SYSTEM_ERROR,
    ErrorCode.VALIDATION_ERROR: ErrorCategory.SYSTEM_ERROR,
    ErrorCode.INTERNAL_ERROR: ErrorCategory.SYSTEM_ERROR,
}


class StructuredError(BaseModel):
    """Structured error payload exchanged between stages, orchestrator, and API."""

    code: ErrorCode
    message: str
    stage: str
    details: dict[str, Any] = Field(default_factory=dict)

    @computed_field
    @property
    def category(self) -> ErrorCategory:
        return self.code.category

    @computed_field
    @property
    def is_repairable(self) -> bool:
        return self.code.is_repairable


class AdapterError(Exception):
    """Base exception raised by adapters carrying a sanitized StructuredError."""

    def __init__(self, error: StructuredError) -> None:
        self.error = error
        super().__init__(error.message)


class DatabaseExecutionError(AdapterError):
    """Structured database runtime, security authorizer, or timeout error."""
