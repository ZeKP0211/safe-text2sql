"""Unit tests for PipelineOrchestrator stage sequencing, status mapping, and isolation (A11)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from backend.contracts import (
    BasePipelineOrchestrator,
    BaseTraceRecorder,
    ChartType,
    ErrorCode,
    ExecutionResult,
    PipelineStatus,
    PresentationResult,
    QueryContext,
    QueryRequest,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
    TraceEvent,
)
from backend.orchestrator import PipelineOrchestrator
from backend.stubs import StubLLMAdapter, StubStage


class _RecordingTraceStub(BaseTraceRecorder):
    def __init__(self) -> None:
        self._events: list[TraceEvent] = []
        self._pending: dict[int, dict[str, Any]] = {}

    def start_stage(
        self,
        trace_id: str,
        stage: StageName,
        *,
        attempt: int = 0,
        input_summary: str = "",
    ) -> int:
        step = len(self._events) + len(self._pending) + 1
        self._pending[step] = {
            "trace_id": trace_id,
            "stage": stage,
            "attempt": attempt,
            "input_summary": input_summary,
        }
        return step

    def end_stage(
        self,
        step_index: int,
        *,
        status: StageStatus,
        output_summary: str = "",
        error: Optional[StructuredError] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> TraceEvent:
        meta = self._pending.pop(step_index)
        event = TraceEvent(
            trace_id=meta["trace_id"],
            step_index=step_index,
            stage=meta["stage"],
            status=status,
            attempt=meta["attempt"],
            started_at=datetime.now(timezone.utc).isoformat(),
            duration_ms=1.0,
            input_summary=meta["input_summary"],
            output_summary=output_summary,
            error=error,
            metadata=metadata or {},
        )
        self._events.append(event)
        return event

    def get_events(self) -> list[TraceEvent]:
        return list(self._events)


def test_orchestrator_runs_five_stages_in_order_with_stub_llm() -> None:
    llm = StubLLMAdapter(responses=["SELECT name FROM departments;"])
    call_order: list[StageName] = []

    def _gen(ctx: QueryContext) -> StageResult:
        call_order.append(StageName.SQL_GENERATOR)
        resp = llm.generate("sys", ctx.request.question)
        ctx.candidate_sql = resp.content
        ctx.token_usage = ctx.token_usage.add(resp.usage)
        return StageResult(stage=StageName.SQL_GENERATOR, status=StageStatus.SUCCESS)

    def _val(ctx: QueryContext) -> StageResult:
        call_order.append(StageName.SQL_VALIDATOR)
        ctx.validated_sql = ctx.candidate_sql
        return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

    def _exec(ctx: QueryContext) -> StageResult:
        call_order.append(StageName.QUERY_EXECUTOR)
        ctx.execution_result = ExecutionResult(
            columns=["name"],
            column_types={"name": "TEXT"},
            rows=[{"name": "研发部"}],
            row_count=1,
        )
        return StageResult(stage=StageName.QUERY_EXECUTOR, status=StageStatus.SUCCESS)

    def _pres(ctx: QueryContext) -> StageResult:
        call_order.append(StageName.RESULT_PRESENTER)
        assert ctx.execution_result is not None
        ctx.presentation = PresentationResult(
            columns=ctx.execution_result.columns,
            column_types=ctx.execution_result.column_types,
            rows=ctx.execution_result.rows,
            row_count=ctx.execution_result.row_count,
            recommended_chart=ChartType.TABLE,
        )
        return StageResult(stage=StageName.RESULT_PRESENTER, status=StageStatus.SUCCESS)

    def _schema(ctx: QueryContext) -> StageResult:
        call_order.append(StageName.SCHEMA_PROVIDER)
        return StageResult(stage=StageName.SCHEMA_PROVIDER, status=StageStatus.SUCCESS)

    recorder = _RecordingTraceStub()
    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER, handler=_schema),
        sql_generator=StubStage(StageName.SQL_GENERATOR, handler=_gen),
        sql_validator=StubStage(StageName.SQL_VALIDATOR, handler=_val),
        query_executor=StubStage(StageName.QUERY_EXECUTOR, handler=_exec),
        result_presenter=StubStage(StageName.RESULT_PRESENTER, handler=_pres),
        trace_recorder=recorder,
    )
    assert isinstance(orchestrator, BasePipelineOrchestrator)

    response = orchestrator.run(QueryRequest(question="列出所有部门"))
    assert response.status == PipelineStatus.SUCCESS
    assert response.sql == "SELECT name FROM departments;"
    assert response.data is not None
    assert response.data.rows == [{"name": "研发部"}]
    assert response.error is None
    assert response.token_usage.total_tokens > 0
    assert call_order == [
        StageName.SCHEMA_PROVIDER,
        StageName.SQL_GENERATOR,
        StageName.SQL_VALIDATOR,
        StageName.QUERY_EXECUTOR,
        StageName.RESULT_PRESENTER,
    ]
    assert len(response.trace) == 5
    assert len(recorder.get_events()) == 5


def test_orchestrator_halts_immediately_on_blocked_or_failed_stage() -> None:
    blocked_err = StructuredError(
        code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
        message="禁止访问敏感表",
        stage=StageName.SQL_VALIDATOR.value,
    )
    executor_stub = StubStage(StageName.QUERY_EXECUTOR)
    presenter_stub = StubStage(StageName.RESULT_PRESENTER)

    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER),
        sql_generator=StubStage(StageName.SQL_GENERATOR),
        sql_validator=StubStage(
            StageName.SQL_VALIDATOR,
            result=StageResult(
                stage=StageName.SQL_VALIDATOR,
                status=StageStatus.BLOCKED,
                error=blocked_err,
            ),
        ),
        query_executor=executor_stub,
        result_presenter=presenter_stub,
    )

    response = orchestrator.run(QueryRequest(question="查敏感表"))
    assert response.status == PipelineStatus.BLOCKED
    assert response.data is None
    assert response.error is not None
    assert response.error.code == ErrorCode.FORBIDDEN_TABLE_ACCESS
    assert executor_stub.call_count == 0
    assert presenter_stub.call_count == 0
    assert len(response.trace) == 3


def test_orchestrator_catches_unhandled_stage_exception() -> None:
    def _boom(_ctx: QueryContext) -> StageResult:
        raise RuntimeError("unexpected crash")

    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER),
        sql_generator=StubStage(StageName.SQL_GENERATOR, handler=_boom),
        sql_validator=StubStage(StageName.SQL_VALIDATOR),
        query_executor=StubStage(StageName.QUERY_EXECUTOR),
        result_presenter=StubStage(StageName.RESULT_PRESENTER),
    )

    response = orchestrator.run(QueryRequest(question="触发异常"))
    assert response.status == PipelineStatus.FAILED
    assert response.data is None
    assert response.error is not None
    assert response.error.code == ErrorCode.INTERNAL_ERROR
    assert len(response.trace) == 2
    assert response.trace[-1].status == StageStatus.FAILED


def test_orchestrator_propagates_generator_raw_output_into_trace() -> None:
    """End-to-end: the real SQLGenerator's metadata.raw_output reaches response.trace[]."""
    from backend.contracts import ColumnSchema, SchemaMetadata, TableSchema
    from backend.stages.generator import SQLGenerator

    schema = SchemaMetadata(
        dialect="sqlite",
        tables=[TableSchema(name="t", columns=[ColumnSchema(name="id", data_type="INTEGER")])],
        allowed_tables=["t"],
        allowed_columns={"t": ["id"]},
    )
    raw = "SQL:\n```sql\nSELECT id FROM t;\n```\n以上是查询。"
    llm = StubLLMAdapter(responses=[raw])

    def _schema(ctx: QueryContext) -> StageResult:
        ctx.schema_metadata = schema
        return StageResult(stage=StageName.SCHEMA_PROVIDER, status=StageStatus.SUCCESS)

    def _val(ctx: QueryContext) -> StageResult:
        ctx.validated_sql = ctx.candidate_sql
        return StageResult(stage=StageName.SQL_VALIDATOR, status=StageStatus.SUCCESS)

    def _exec(ctx: QueryContext) -> StageResult:
        ctx.execution_result = ExecutionResult(
            columns=["id"], column_types={"id": "INTEGER"}, rows=[{"id": 1}], row_count=1
        )
        return StageResult(stage=StageName.QUERY_EXECUTOR, status=StageStatus.SUCCESS)

    def _pres(ctx: QueryContext) -> StageResult:
        ctx.presentation = PresentationResult(
            columns=["id"], column_types={"id": "INTEGER"}, rows=[{"id": 1}], row_count=1,
            recommended_chart=ChartType.TABLE,
        )
        return StageResult(stage=StageName.RESULT_PRESENTER, status=StageStatus.SUCCESS)

    orchestrator = PipelineOrchestrator(
        schema_provider=StubStage(StageName.SCHEMA_PROVIDER, handler=_schema),
        sql_generator=SQLGenerator(llm),
        sql_validator=StubStage(StageName.SQL_VALIDATOR, handler=_val),
        query_executor=StubStage(StageName.QUERY_EXECUTOR, handler=_exec),
        result_presenter=StubStage(StageName.RESULT_PRESENTER, handler=_pres),
    )
    response = orchestrator.run(QueryRequest(question="列出 t 的 id"))
    assert response.status == PipelineStatus.SUCCESS
    generator_event = next(event for event in response.trace if event.stage == StageName.SQL_GENERATOR)
    assert generator_event.metadata["raw_output"] == raw
    assert generator_event.metadata["provider"] == "stub"
    assert generator_event.metadata["model"] == "stub-llm-v1"
