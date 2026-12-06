"""Unit tests for TraceRecorder and observability metrics (A31)."""

from __future__ import annotations

import pytest

from backend.contracts import (
    BaseTraceRecorder,
    ErrorCode,
    StageName,
    StageStatus,
    StructuredError,
)
from backend.observability import TraceMetrics, TraceRecorder


def test_trace_recorder_records_ordered_spans_sanitizes_summaries_and_computes_metrics() -> None:
    recorder = TraceRecorder(max_summary_length=60)
    assert isinstance(recorder, BaseTraceRecorder)

    s1 = recorder.start_stage(
        "tr_001",
        StageName.SCHEMA_PROVIDER,
        attempt=0,
        input_summary="dialect=sqlite\n  policy=ecommerce",
    )
    ev1 = recorder.end_stage(
        s1,
        status=StageStatus.SUCCESS,
        output_summary="Loaded 6 whitelisted tables",
        metadata={"tables": 6},
    )
    assert s1 == 1
    assert ev1.step_index == 1
    assert ev1.trace_id == "tr_001"
    assert ev1.attempt == 0
    assert ev1.duration_ms >= 0.0
    assert ev1.input_summary == "dialect=sqlite policy=ecommerce"
    assert ev1.metadata == {"tables": 6}

    s2 = recorder.start_stage(
        "tr_001",
        StageName.SQL_VALIDATOR,
        attempt=0,
        input_summary="SELECT " + ("x, " * 40) + "FROM orders;",
    )
    err = StructuredError(
        code=ErrorCode.UNKNOWN_COLUMN,
        message="未知字段",
        stage=StageName.SQL_VALIDATOR.value,
    )
    ev2 = recorder.end_stage(
        s2,
        status=StageStatus.FAILED,
        output_summary="Failed: UNKNOWN_COLUMN",
        error=err,
    )
    assert s2 == 2
    assert len(ev2.input_summary) == 60
    assert ev2.input_summary.endswith("...")
    assert ev2.error is not None and ev2.error.code == ErrorCode.UNKNOWN_COLUMN

    s3 = recorder.start_stage(
        "tr_001",
        StageName.SQL_REPAIRER,
        attempt=1,
        input_summary="attempt=1, error=UNKNOWN_COLUMN",
    )
    recorder.end_stage(s3, status=StageStatus.SUCCESS, output_summary="SELECT id FROM orders;")

    events = recorder.get_events()
    assert [ev.step_index for ev in events] == [1, 2, 3]

    metrics = recorder.get_metrics()
    assert isinstance(metrics, TraceMetrics)
    assert metrics.total_steps == 3
    assert metrics.total_duration_ms >= 0.0
    assert metrics.repair_steps == 1
    assert metrics.status_counts == {"success": 2, "failed": 1}
    assert metrics.error_codes == ["UNKNOWN_COLUMN"]
    assert set(metrics.stage_durations_ms.keys()) == {
        "schema_provider",
        "sql_validator",
        "sql_repairer",
    }

    # Reset clears internal state completely.
    recorder.reset()
    assert recorder.get_events() == []
    assert recorder.start_stage("tr_002", StageName.SCHEMA_PROVIDER) == 1


def test_trace_recorder_rejects_unknown_or_double_ended_step_index() -> None:
    recorder = TraceRecorder()
    with pytest.raises(KeyError):
        recorder.end_stage(99, status=StageStatus.SUCCESS)

    step = recorder.start_stage("tr_dup", StageName.SQL_GENERATOR)
    recorder.end_stage(step, status=StageStatus.SUCCESS)
    with pytest.raises(KeyError):
        recorder.end_stage(step, status=StageStatus.SUCCESS)
