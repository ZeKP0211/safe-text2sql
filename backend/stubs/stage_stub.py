"""Configurable stage test double implementing BaseStage."""

from __future__ import annotations

from typing import Callable, Optional

from backend.contracts import (
    BaseStage,
    QueryContext,
    StageName,
    StageResult,
    StageStatus,
)


class StubStage(BaseStage):
    """Configurable BaseStage stub for isolated PipelineOrchestrator testing."""

    def __init__(
        self,
        stage_name: StageName,
        *,
        result: Optional[StageResult] = None,
        handler: Optional[Callable[[QueryContext], StageResult]] = None,
    ) -> None:
        self._name = stage_name
        self._result = result
        self._handler = handler
        self.call_count = 0

    @property
    def name(self) -> StageName:
        return self._name

    def run(self, context: QueryContext) -> StageResult:
        self.call_count += 1
        if self._handler is not None:
            return self._handler(context)
        if self._result is not None:
            return self._result
        return StageResult(
            stage=self._name,
            status=StageStatus.SUCCESS,
            output_summary=f"Stub stage {self._name.value} succeeded",
        )
