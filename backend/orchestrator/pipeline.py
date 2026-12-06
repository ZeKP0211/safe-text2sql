"""Central PipelineOrchestrator implementing BasePipelineOrchestrator (A11 + A23).

Integration Point 1 (end of Week 2) scope:
- Strictly orchestrates the 5-stage linear pipeline in no-repair mode:
  SchemaProvider -> SQLGenerator -> SQLValidator -> QueryExecutor -> ResultPresenter
- Reserves constructor injection hooks for `sql_repairer` and `trace_recorder` (activated in
  Phase 3 tasks A30 & A31) without coupling to any concrete stage, LLM SDK, or database driver.
- Ensures per-request state isolation, uniform status/error mapping, and structured TraceEvents.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

from backend.contracts import (
    BasePipelineOrchestrator,
    BaseStage,
    BaseTraceRecorder,
    ErrorCode,
    PipelineStatus,
    QueryContext,
    QueryRequest,
    QueryResponse,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
    TraceEvent,
)


class PipelineOrchestrator(BasePipelineOrchestrator):
    """Central orchestrator coordinating injected BaseStage instances via QueryContext."""

    def __init__(
        self,
        *,
        schema_provider: BaseStage,
        sql_generator: BaseStage,
        sql_validator: BaseStage,
        query_executor: BaseStage,
        result_presenter: BaseStage,
        sql_repairer: Optional[BaseStage] = None,
        trace_recorder: Optional[BaseTraceRecorder] = None,
        max_repair_attempts: int = 0,
    ) -> None:
        self._schema_provider = schema_provider
        self._sql_generator = sql_generator
        self._sql_validator = sql_validator
        self._query_executor = query_executor
        self._result_presenter = result_presenter
        # Reserved for Phase 3 (A30 bounded repair loop & A31 TraceRecorder).
        self._sql_repairer = sql_repairer
        self._trace_recorder = trace_recorder
        self._max_repair_attempts = max(0, int(max_repair_attempts))

    def run(self, request: QueryRequest) -> QueryResponse:
        started_perf = time.perf_counter()
        context = QueryContext(
            request=request,
            dialect=request.dialect,
            max_repair_attempts=self._max_repair_attempts,
        )

        ordered_stages: list[BaseStage] = [
            self._schema_provider,
            self._sql_generator,
            self._sql_validator,
            self._query_executor,
            self._result_presenter,
        ]

        final_status = PipelineStatus.SUCCESS
        for stage in ordered_stages:
            stage_result = self._execute_stage(context, stage, attempt=0)
            if stage_result.status == StageStatus.BLOCKED:
                final_status = PipelineStatus.BLOCKED
                if stage_result.error is not None:
                    context.last_error = stage_result.error
                break
            if stage_result.status == StageStatus.FAILED:
                final_status = PipelineStatus.FAILED
                if stage_result.error is not None:
                    context.last_error = stage_result.error
                break

        total_duration_ms = round((time.perf_counter() - started_perf) * 1000.0, 3)

        # Expose validated SQL when available, otherwise candidate SQL for audit/debugging.
        sql_for_response = context.validated_sql or context.candidate_sql
        data_for_response = (
            context.presentation if final_status == PipelineStatus.SUCCESS else None
        )
        error_for_response = (
            None if final_status == PipelineStatus.SUCCESS else context.last_error
        )

        return QueryResponse(
            trace_id=context.trace_id,
            status=final_status,
            question=request.question,
            dialect=context.dialect,
            sql=sql_for_response,
            data=data_for_response,
            error=error_for_response,
            risk_warnings=list(context.risk_warnings),
            repair_count=context.repair_count,
            repair_history=list(context.repair_history),
            total_duration_ms=total_duration_ms,
            token_usage=context.token_usage,
            trace=list(context.trace_events),
        )

    def _execute_stage(
        self,
        context: QueryContext,
        stage: BaseStage,
        *,
        attempt: int = 0,
    ) -> StageResult:
        input_summary = self._summarize_stage_input(context, stage.name)
        step_index = len(context.trace_events) + 1
        started_at = datetime.now(timezone.utc).isoformat()
        stage_start = time.perf_counter()

        if self._trace_recorder is not None:
            step_index = self._trace_recorder.start_stage(
                context.trace_id,
                stage.name,
                attempt=attempt,
                input_summary=input_summary,
            )

        try:
            result = stage.run(context)
        except Exception as exc:
            error = StructuredError(
                code=ErrorCode.INTERNAL_ERROR,
                message=f"阶段 '{stage.name.value}' 发生未预期内部异常。",
                stage=stage.name.value,
                details={"reason": type(exc).__name__},
            )
            context.last_error = error
            result = StageResult(
                stage=stage.name,
                status=StageStatus.FAILED,
                output_summary=f"Unhandled exception: {type(exc).__name__}",
                error=error,
            )

        duration_ms = round((time.perf_counter() - stage_start) * 1000.0, 3)

        if self._trace_recorder is not None:
            event = self._trace_recorder.end_stage(
                step_index,
                status=result.status,
                output_summary=result.output_summary,
                error=result.error,
                metadata=result.metadata,
            )
        else:
            event = TraceEvent(
                trace_id=context.trace_id,
                step_index=step_index,
                stage=stage.name,
                status=result.status,
                attempt=attempt,
                started_at=started_at,
                duration_ms=duration_ms,
                input_summary=input_summary,
                output_summary=result.output_summary,
                error=result.error,
                metadata=dict(result.metadata),
            )

        context.trace_events.append(event)
        return result

    @staticmethod
    def _summarize_stage_input(context: QueryContext, stage_name: StageName) -> str:
        if stage_name == StageName.SCHEMA_PROVIDER:
            return f"dialect={context.dialect}"
        if stage_name == StageName.SQL_GENERATOR:
            return context.request.question[:200]
        if stage_name == StageName.SQL_VALIDATOR:
            return (context.candidate_sql or "")[:300]
        if stage_name == StageName.QUERY_EXECUTOR:
            return f"readonly=True, max_rows={context.request.max_rows}"
        if stage_name == StageName.RESULT_PRESENTER:
            if context.execution_result is None:
                return "no execution result"
            return (
                f"{context.execution_result.row_count} rows x "
                f"{len(context.execution_result.columns)} columns"
            )
        return ""
