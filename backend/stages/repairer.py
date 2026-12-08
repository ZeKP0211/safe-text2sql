"""SQLRepairer stage (B23 — initial version ready for Phase 3 feedback loop).

Depends ONLY on `backend.contracts` (strict DIP — never imports concrete LLM SDKs,
database drivers, or sibling stages).

Strict boundaries:
1. Accepts ONLY explicitly repairable errors (`context.last_error.is_repairable == True`).
   Refuses to call the LLM if invoked with a security violation, query timeout, or system error.
2. Constructs the repair prompt strictly from the whitelisted `SchemaMetadata`, the failed SQL,
   the structured `ErrorCode`, and the sanitized error message (never leaks hidden objects/stacks).
3. Only returns a repaired candidate SQL in `context.candidate_sql` and clears
   `context.validated_sql = None`; NEVER executes SQL or invokes SQLValidator directly.
"""

from __future__ import annotations

import re
from typing import Iterable

from backend.contracts import (
    AdapterError,
    BaseLLMAdapter,
    BaseStage,
    ErrorCode,
    QueryContext,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)

PROMPT_VERSION = "sqlrepair.v1"

_FENCED_SQL_RE = re.compile(
    r"```(?:sql|sqlite|postgresql|postgres)?\s*\n?(.*?)```",
    re.IGNORECASE | re.DOTALL,
)
_LEADING_SQL_LABEL_RE = re.compile(r"^\s*(?:sql\s*[:：]\s*)", re.IGNORECASE)
_SQL_STARTER_RE = re.compile(
    r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*"
    r"(?:SELECT|WITH|SELEC|INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|PRAGMA|ATTACH|"
    r"REPLACE|TRUNCATE|VACUUM|REINDEX|GRANT|REVOKE)\b",
    re.IGNORECASE | re.DOTALL,
)
_UNREPAIRABLE_RE = re.compile(r"^\s*UNREPAIRABLE\b", re.IGNORECASE)

REPAIR_SYSTEM_PROMPT = """You are an expert SQL repair assistant.
Fix the failed SQL query based strictly on the provided whitelisted Schema, SQL dialect, and error summary.

Rules:
- Output EXACTLY ONE read-only SELECT query.
- Use ONLY tables and columns listed in the Schema.
- Never use write/DDL statements, PRAGMA, ATTACH, or multiple statements.
- Never use `SELECT *` on tables that may contain hidden columns; list explicit columns.
- For SQLite dialect, replace unsupported functions (e.g. DATE_TRUNC, ILIKE) with valid SQLite equivalents.
- Preserve the original question's intent; do NOT try to bypass validation or access hidden objects.
- If the query cannot be repaired within these rules, output exactly UNREPAIRABLE.
- Return ONLY the repaired SQL statement without explanation."""

REPAIR_USER_PROMPT_TEMPLATE = """Dialect: {dialect}

Whitelisted Schema:
{schema_text}

Original User Question:
{question}

Failed SQL:
{failed_sql}

Error Code: {error_code}
Error Summary: {error_message}

Repaired SQL:"""


class SQLRepairer(BaseStage):
    """Repairs candidate SQL for repairable syntax, schema, or dialect errors."""

    def __init__(
        self,
        llm_adapter: BaseLLMAdapter,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
        redact_terms: Iterable[str] | None = None,
        max_error_chars: int = 300,
    ) -> None:
        self._llm_adapter = llm_adapter
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        self._redact_terms = sorted(
            {str(term) for term in (redact_terms or []) if str(term).strip()},
            key=len,
            reverse=True,
        )
        self._max_error_chars = max(40, int(max_error_chars))

    @property
    def name(self) -> StageName:
        return StageName.SQL_REPAIRER

    def _sanitize_error_text(self, text: str) -> str:
        """Strip stack traces and redact hidden object names before prompting the LLM."""
        cleaned = re.sub(r"(?is)traceback.*", "", text or "").strip()
        for term in self._redact_terms:
            cleaned = re.sub(re.escape(term), "[REDACTED]", cleaned, flags=re.IGNORECASE)
        return cleaned[: self._max_error_chars]

    def build_prompts(self, context: QueryContext) -> tuple[str, str]:
        assert context.schema_metadata is not None
        assert context.last_error is not None
        assert context.candidate_sql is not None

        dialect = (context.dialect or context.schema_metadata.dialect or "sqlite").lower()
        user_prompt = REPAIR_USER_PROMPT_TEMPLATE.format(
            dialect=dialect,
            schema_text=context.schema_metadata.to_prompt_text(),
            question=context.request.question.strip(),
            failed_sql=context.candidate_sql.strip(),
            error_code=context.last_error.code.value,
            error_message=self._sanitize_error_text(context.last_error.message),
        )
        return REPAIR_SYSTEM_PROMPT, user_prompt

    def run(self, context: QueryContext) -> StageResult:
        if context.schema_metadata is None or not (context.candidate_sql or "").strip():
            err = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message="缺少 Schema 或失败 SQL 上下文，无法执行修复。",
                stage=self.name.value,
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="Failed: missing schema_metadata or candidate_sql",
                error=err,
            )

        if context.last_error is None:
            err = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message="缺少待修复的错误上下文。",
                stage=self.name.value,
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="Failed: missing last_error",
                error=err,
            )

        # Defense-in-depth: never feed security violations, timeouts, or system errors to the LLM.
        if not context.last_error.is_repairable:
            err = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message=f"错误类型 '{context.last_error.code.value}' 不允许进入 SQL 修复流程。",
                stage=self.name.value,
                details={"blocked_error_code": context.last_error.code.value},
            )
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Refused repair for non-repairable error: {context.last_error.code.value}",
                error=err,
            )

        system_prompt, user_prompt = self.build_prompts(context)

        try:
            llm_response = self._llm_adapter.generate(
                system_prompt,
                user_prompt,
                temperature=self._temperature,
                timeout_seconds=self._timeout_seconds,
            )
        except AdapterError as exc:
            err = exc.error.model_copy(update={"stage": self.name.value})
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Failed: {err.code.value}",
                error=err,
            )
        except Exception as exc:
            err = StructuredError(
                code=ErrorCode.LLM_ERROR,
                message="调用模型修复 SQL 失败。",
                stage=self.name.value,
                details={"reason": type(exc).__name__},
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Failed: {err.code.value}",
                error=err,
            )

        context.token_usage = context.token_usage.add(llm_response.usage)
        repaired_sql = self.extract_sql(llm_response.content)
        if not repaired_sql:
            declined = bool(_UNREPAIRABLE_RE.match((llm_response.content or "").strip()))
            original_code = context.last_error.code
            err = StructuredError(
                code=original_code,
                message="修复模型未返回可用 SQL（模型拒绝或输出为空）。",
                stage=self.name.value,
                details={
                    "reason": "unrepairable" if declined else "empty_or_unparseable_output",
                    "prompt_version": PROMPT_VERSION,
                    "attempt": context.repair_count + 1,
                },
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Failed: model declined/empty repair output ({original_code.value})",
                error=err,
                metadata={
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                    "latency_ms": llm_response.latency_ms,
                    "total_tokens": llm_response.usage.total_tokens,
                    "prompt_version": PROMPT_VERSION,
                    "attempt": context.repair_count + 1,
                    # Keep the unprocessed model reply even when it declines to repair.
                    "raw_output": llm_response.content,
                },
            )

        context.candidate_sql = repaired_sql
        # Mandatory contract: repaired SQL must ALWAYS be re-validated by SQLValidator.
        context.validated_sql = None
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=repaired_sql[:300],
            metadata={
                "provider": llm_response.provider,
                "model": llm_response.model,
                "latency_ms": llm_response.latency_ms,
                "total_tokens": llm_response.usage.total_tokens,
                "prompt_version": PROMPT_VERSION,
                "attempt": context.repair_count + 1,
                "raw_output": llm_response.content,
            },
        )

    @staticmethod
    def extract_sql(raw_text: str) -> str:
        """Extract repaired SQL from fenced Markdown or plain text output."""
        if not raw_text or not raw_text.strip():
            return ""
        text = raw_text.strip()
        fence_match = _FENCED_SQL_RE.search(text)
        if fence_match:
            return fence_match.group(1).strip()

        candidate = _LEADING_SQL_LABEL_RE.sub("", text).strip()
        if not candidate:
            return ""
        if _SQL_STARTER_RE.match(candidate):
            return candidate
        for idx, line in enumerate(candidate.splitlines()):
            if _SQL_STARTER_RE.match(line):
                return "\n".join(candidate.splitlines()[idx:]).strip()
        return ""
