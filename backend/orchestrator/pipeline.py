"""Central PipelineOrchestrator implementing BasePipelineOrchestrator (A11 + A23 + A30 + A31).

Controlled Feedback State Machine (A30):
1. Runs `SchemaProvider -> SQLGenerator` once (attempt=0).
2. Enters the bounded validate-execute loop:
   `SQLValidator -> QueryExecutor`
   - If `SQLValidator` or `QueryExecutor` returns `StageStatus.BLOCKED` (security violation
     or `QUERY_TIMEOUT`), immediately terminates with `PipelineStatus.BLOCKED` (NEVER repairs).
   - If `SQLValidator` or `QueryExecutor` returns `StageStatus.FAILED` with a repairable error
     (`error.is_repairable == True`) AND `sql_repairer` is configured:
     - If `repair_count < max_repair_attempts` (hard-capped at <= 2):
       invokes `SQLRepairer`, records `RepairRecord(attempt=1..2)`, clears `validated_sql`,
       and **unconditionally routes back to `SQLValidator`** (mandatory post-repair re-check).
     - If `repair_count >= max_repair_attempts` (budget exhausted after >= 1 repair):
       terminates with `PipelineStatus.FAILED` and `ErrorCode.MAX_REPAIR_EXCEEDED`.
   - Non-repairable failures (`LLM_ERROR`, `DATABASE_ERROR`, `INTERNAL_ERROR`, repairer failure)
     terminate immediately with `PipelineStatus.FAILED`.
3. On successful execution, runs `ResultPresenter` and returns `PipelineStatus.SUCCESS`.

Observability & Concurrency Isolation (A31 + A32):
- Each `run(request)` creates a brand-new `QueryContext` and (by default) a dedicated
  `TraceRecorder` instance, guaranteeing strict isolation across concurrent requests.
"""

from __future__ import annotations

import time
from typing import Callable, Optional

from backend.contracts import (
    BasePipelineOrchestrator,
    BaseStage,
    BaseTraceRecorder,
    ErrorCode,
    PipelineStatus,
    QueryContext,
    QueryRequest,
    QueryResponse,
    RepairRecord,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)
from backend.observability import TraceRecorder

# Architectural invariant (Plan §3.1 & A30): at most 2 controlled repair attempts after generation.
HARD_MAX_REPAIR_ATTEMPTS = 2


class PipelineOrchestrator(BasePipelineOrchestrator):
    """Central orchestrator with bounded SQL repair feedback loop and per-request tracing."""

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
        trace_recorder_factory: Optional[Callable[[], BaseTraceRecorder]] = None,
        max_repair_attempts: Optional[int] = None,
    ) -> None:
        self._schema_provider = schema_provider
        self._sql_generator = sql_generator
        self._sql_validator = sql_validator
        self._query_executor = query_executor
        self._result_presenter = result_presenter
        self._sql_repairer = sql_repairer
        self._shared_trace_recorder = trace_recorder
        self._trace_recorder_factory = trace_recorder_factory

        if max_repair_attempts is None:
            resolved_max = HARD_MAX_REPAIR_ATTEMPTS if sql_repairer is not None else 0
        else:
            resolved_max = max(0, min(int(max_repair_attempts), HARD_MAX_REPAIR_ATTEMPTS))
        self._max_repair_attempts = resolved_max if sql_repairer is not None else 0

    def _resolve_trace_recorder(self) -> BaseTraceRecorder:
        if self._trace_recorder_factory is not None:
            return self._trace_recorder_factory()
        if self._shared_trace_recorder is not None:
            return self._shared_trace_recorder
        return TraceRecorder()

    def run(self, request: QueryRequest) -> QueryResponse:
        started_perf = time.perf_counter()
        recorder = self._resolve_trace_recorder()
        context = QueryContext(
            request=request,
            dialect=request.dialect,
            max_repair_attempts=self._max_repair_attempts,
        )

        final_status = self._run_state_machine(context, recorder)
        total_duration_ms = round((time.perf_counter() - started_perf) * 1000.0, 3)

        # Expose validated SQL when available, otherwise last candidate SQL for audit/debugging.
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

    def _run_state_machine(
        self, context: QueryContext, recorder: BaseTraceRecorder
    ) -> PipelineStatus:
        # Phase 1: SchemaProvider -> SQLGenerator (attempt=0, non-repairable)
        for init_stage in (self._schema_provider, self._sql_generator):
            res = self._execute_stage(context, recorder, init_stage, attempt=0)
            if res.status == StageStatus.BLOCKED:
                self._capture_error(context, res)
                return PipelineStatus.BLOCKED
            if res.status == StageStatus.FAILED:
                self._capture_error(context, res)
                # If SQLGenerator failed because the LLM emitted NOT_A_SQL_QUERY or refusal prose,
                # still give SQLValidator a chance to classify explicit attack requests as BLOCKED.
                reason = res.error.details.get("reason") if res.error is not None else None
                if (
                    init_stage is self._sql_generator
                    and not (context.candidate_sql or "").strip()
                    and reason in {"non_sql_query", "no_sql_extracted"}
                ):
                    check_fn = getattr(self._sql_validator, "check_request_security", None)
                    if callable(check_fn) and check_fn(context.request.question) is not None:
                        val_res = self._execute_stage(
                            context, recorder, self._sql_validator, attempt=0
                        )
                        if val_res.status == StageStatus.BLOCKED:
                            self._capture_error(context, val_res)
                            return PipelineStatus.BLOCKED
                return PipelineStatus.FAILED

        # Phase 2: Bounded Validate -> Execute -> (optional Repair -> Validate) loop
        current_attempt = 0
        while True:
            # Mandatory validation before ANY execution (both initial and post-repair).
            val_res = self._execute_stage(
                context, recorder, self._sql_validator, attempt=current_attempt
            )
            if val_res.status == StageStatus.BLOCKED:
                self._capture_error(context, val_res)
                return PipelineStatus.BLOCKED

            if val_res.status == StageStatus.FAILED:
                self._capture_error(context, val_res)
                should_continue, terminal_status = self._try_controlled_repair(
                    context,
                    recorder,
                    failed_stage=StageName.SQL_VALIDATOR,
                )
                if not should_continue:
                    return terminal_status
                current_attempt = context.repair_count
                continue

            # Clear warnings from any earlier failed execution attempt before running executor.
            context.risk_warnings = []
            exec_res = self._execute_stage(
                context, recorder, self._query_executor, attempt=current_attempt
            )
            if exec_res.status == StageStatus.BLOCKED:
                self._capture_error(context, exec_res)
                return PipelineStatus.BLOCKED

            if exec_res.status == StageStatus.FAILED:
                self._capture_error(context, exec_res)
                should_continue, terminal_status = self._try_controlled_repair(
                    context,
                    recorder,
                    failed_stage=StageName.QUERY_EXECUTOR,
                )
                if not should_continue:
                    return terminal_status
                current_attempt = context.repair_count
                continue

            # Execution succeeded -> proceed to presentation.
            break

        # Phase 3: ResultPresenter
        pres_res = self._execute_stage(
            context, recorder, self._result_presenter, attempt=current_attempt
        )
        if pres_res.status == StageStatus.BLOCKED:
            self._capture_error(context, pres_res)
            return PipelineStatus.BLOCKED
        if pres_res.status == StageStatus.FAILED:
            self._capture_error(context, pres_res)
            return PipelineStatus.FAILED

        return PipelineStatus.SUCCESS

    def _try_controlled_repair(
        self,
        context: QueryContext,
        recorder: BaseTraceRecorder,
        *,
        failed_stage: StageName,
    ) -> tuple[bool, PipelineStatus]:
        """Decide whether a failed stage may enter SQLRepairer under strict safety bounds.

        Returns `(should_continue_to_validator, terminal_status_if_stopping)`.
        """
        trigger_error = context.last_error
        if trigger_error is None:
            return False, PipelineStatus.FAILED

        # Hard safety rule: security violations, timeouts, and system errors NEVER repair.
        if trigger_error.code.is_security_violation or trigger_error.code == ErrorCode.QUERY_TIMEOUT:
            return False, PipelineStatus.BLOCKED
        if not trigger_error.is_repairable:
            return False, PipelineStatus.FAILED

        # No-repair mode (Integration Point 1 / sql_repairer omitted / max_repair_attempts == 0).
        if self._sql_repairer is None or self._max_repair_attempts <= 0:
            return False, PipelineStatus.FAILED

        # Bounded repair budget exhausted after previous attempt(s).
        if context.repair_count >= self._max_repair_attempts:
            context.last_error = StructuredError(
                code=ErrorCode.MAX_REPAIR_EXCEEDED,
                message=(
                    f"SQL 自动修复已达到最大重试次数（{self._max_repair_attempts} 次），"
                    "仍未能通过校验或执行。"
                ),
                stage=failed_stage.value,
                details={
                    "max_repair_attempts": self._max_repair_attempts,
                    "repair_count": context.repair_count,
                    "last_error_code": trigger_error.code.value,
                    "last_error_message": trigger_error.message,
                },
            )
            return False, PipelineStatus.FAILED

        next_attempt = context.repair_count + 1
        failed_sql = (context.candidate_sql or context.validated_sql or "").strip()
        repair_input_summary = f"attempt={next_attempt}, error={trigger_error.code.value}"

        # Clear validated_sql before invoking repairer so stale SQL can never be executed.
        context.validated_sql = None
        context.execution_result = None

        repair_res = self._execute_stage(
            context,
            recorder,
            self._sql_repairer,
            attempt=next_attempt,
            input_summary_override=repair_input_summary,
        )

        if repair_res.status == StageStatus.BLOCKED:
            self._capture_error(context, repair_res)
            return False, PipelineStatus.BLOCKED

        if repair_res.status != StageStatus.SUCCESS or not (context.candidate_sql or "").strip():
            self._capture_error(context, repair_res)
            return False, PipelineStatus.FAILED

        repaired_sql = context.candidate_sql.strip()
        # Belt-and-suspenders: force re-validation even if a custom repairer set validated_sql.
        context.validated_sql = None
        context.repair_count = next_attempt
        context.repair_history.append(
            RepairRecord(
                attempt=next_attempt,
                failed_sql=failed_sql,
                error_code=trigger_error.code,
                error_message=trigger_error.message,
                repaired_sql=repaired_sql,
            )
        )
        return True, PipelineStatus.SUCCESS

    @staticmethod
    def _capture_error(context: QueryContext, result: StageResult) -> None:
        if result.error is not None:
            context.last_error = result.error

    def _execute_stage(
        self,
        context: QueryContext,
        recorder: BaseTraceRecorder,
        stage: BaseStage,
        *,
        attempt: int = 0,
        input_summary_override: Optional[str] = None,
    ) -> StageResult:
        input_summary = (
            input_summary_override
            if input_summary_override is not None
            else self._summarize_stage_input(context, stage.name)
        )
        step_index = recorder.start_stage(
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

        event = recorder.end_stage(
            step_index,
            status=result.status,
            output_summary=result.output_summary,
            error=result.error,
            metadata=result.metadata,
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
        if stage_name == StageName.SQL_REPAIRER:
            code = context.last_error.code.value if context.last_error else "UNKNOWN"
            return f"attempt={context.repair_count + 1}, error={code}"
        if stage_name == StageName.RESULT_PRESENTER:
            if context.execution_result is None:
                return "no execution result"
            return (
                f"{context.execution_result.row_count} rows x "
                f"{len(context.execution_result.columns)} columns"
            )
        return ""
