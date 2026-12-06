"""Structured per-request TraceRecorder and stage metrics collector (A31).

Implements `backend.contracts.BaseTraceRecorder` with zero dependencies on concrete
stages, orchestrator, adapters, or external SDKs.

Features:
- Records 1-based strictly sequential `step_index`, `stage`, `attempt`, UTC ISO `started_at`,
  monotonic `duration_ms`, truncated single-line `input_summary` / `output_summary`,
  optional `StructuredError`, and `metadata`.
- Thread-safe internal state (`threading.Lock`) with explicit `reset()` support, designed for
  one fresh `TraceRecorder` instance per pipeline request to guarantee concurrent isolation.
- Produces lightweight execution metrics (`TraceMetrics`) summarizing total duration,
  per-stage duration totals, step counts, failed/blocked counts, and repair rounds.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from backend.contracts import (
    BaseTraceRecorder,
    StageName,
    StageStatus,
    StructuredError,
    TraceEvent,
)

_MAX_SUMMARY_LEN = 300


def _sanitize_summary(text: str, max_len: int = _MAX_SUMMARY_LEN) -> str:
    """Normalize summaries into bounded single-line text suitable for frontend TraceTimeline."""
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3] + "..."


@dataclass(frozen=True)
class TraceMetrics:
    """Aggregated observability metrics derived from recorded TraceEvents."""

    total_steps: int = 0
    total_duration_ms: float = 0.0
    stage_durations_ms: dict[str, float] = field(default_factory=dict)
    status_counts: dict[str, int] = field(default_factory=dict)
    repair_steps: int = 0
    error_codes: list[str] = field(default_factory=list)


@dataclass
class _OpenSpan:
    trace_id: str
    step_index: int
    stage: StageName
    attempt: int
    started_at: str
    start_perf: float
    input_summary: str


class TraceRecorder(BaseTraceRecorder):
    """In-memory per-request implementation of BaseTraceRecorder."""

    def __init__(self, *, max_summary_length: int = _MAX_SUMMARY_LEN) -> None:
        self._lock = threading.Lock()
        self._max_summary_length = max(32, int(max_summary_length))
        self._next_step_index = 1
        self._open_spans: dict[int, _OpenSpan] = {}
        self._events: list[TraceEvent] = []

    def start_stage(
        self,
        trace_id: str,
        stage: StageName,
        *,
        attempt: int = 0,
        input_summary: str = "",
    ) -> int:
        with self._lock:
            step_index = self._next_step_index
            self._next_step_index += 1
            self._open_spans[step_index] = _OpenSpan(
                trace_id=trace_id,
                step_index=step_index,
                stage=stage,
                attempt=max(0, int(attempt)),
                started_at=datetime.now(timezone.utc).isoformat(),
                start_perf=time.perf_counter(),
                input_summary=_sanitize_summary(input_summary, self._max_summary_length),
            )
            return step_index

    def end_stage(
        self,
        step_index: int,
        *,
        status: StageStatus,
        output_summary: str = "",
        error: Optional[StructuredError] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> TraceEvent:
        end_perf = time.perf_counter()
        with self._lock:
            span = self._open_spans.pop(step_index, None)
            if span is None:
                raise KeyError(f"Unknown or already finalized trace step_index: {step_index}")

            duration_ms = round(max(0.0, (end_perf - span.start_perf) * 1000.0), 3)
            event = TraceEvent(
                trace_id=span.trace_id,
                step_index=span.step_index,
                stage=span.stage,
                status=status,
                attempt=span.attempt,
                started_at=span.started_at,
                duration_ms=duration_ms,
                input_summary=span.input_summary,
                output_summary=_sanitize_summary(output_summary, self._max_summary_length),
                error=error,
                metadata=dict(metadata or {}),
            )
            self._events.append(event)
            return event

    def get_events(self) -> list[TraceEvent]:
        with self._lock:
            return sorted(self._events, key=lambda ev: ev.step_index)

    def get_metrics(self) -> TraceMetrics:
        """Compute stage duration breakdown and status/error counters for observability."""
        events = self.get_events()
        stage_durations: dict[str, float] = {}
        status_counts: dict[str, int] = {}
        error_codes: list[str] = []
        repair_steps = 0
        total_duration = 0.0

        for ev in events:
            stage_key = ev.stage.value
            stage_durations[stage_key] = round(
                stage_durations.get(stage_key, 0.0) + ev.duration_ms, 3
            )
            status_key = ev.status.value
            status_counts[status_key] = status_counts.get(status_key, 0) + 1
            total_duration += ev.duration_ms
            if ev.stage == StageName.SQL_REPAIRER:
                repair_steps += 1
            if ev.error is not None:
                error_codes.append(ev.error.code.value)

        return TraceMetrics(
            total_steps=len(events),
            total_duration_ms=round(total_duration, 3),
            stage_durations_ms=stage_durations,
            status_counts=status_counts,
            repair_steps=repair_steps,
            error_codes=error_codes,
        )

    def reset(self) -> None:
        """Clear recorded spans and events."""
        with self._lock:
            self._next_step_index = 1
            self._open_spans.clear()
            self._events.clear()
