"""Query history contracts (C30) — purely additive.

The persistence layer is an *out-of-band* concern: it observes a finished
``QueryResponse`` and never participates in the pipeline. Keeping the port here (rather
than in ``backend/api/``) is what lets ``backend/adapters/`` implement it without
importing the API layer, which `backend/tests/test_architecture.py` forbids.

Import note: use ``from .models import ...`` — ``backend/contracts/__init__.py`` imports
this module, so importing the package back would be circular.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from .models import PipelineStatus, QueryRequest, QueryResponse


class HistoryListItem(BaseModel):
    """Summary row for the history list.

    Deliberately excludes the stored response payload: a list of 20 full snapshots
    would push hundreds of kilobytes on every page load. Fetch ``HistoryDetail`` by id
    only when the user actually wants to re-view one record.
    """

    id: str
    trace_id: str
    created_at: datetime
    question: str
    status: PipelineStatus
    duration_ms: float
    repair_count: int = 0
    row_count: Optional[int] = None
    error_code: Optional[str] = None


class HistoryListResponse(BaseModel):
    """Envelope for ``GET /api/history``.

    ``enabled=False`` means history persistence is switched off — the frontend then
    falls back to its in-memory session list instead of treating it as an outage.
    """

    enabled: bool
    items: list[HistoryListItem] = Field(default_factory=list)
    has_more: bool = False


class HistoryDetail(BaseModel):
    """Full record required to re-render a past query without re-running it."""

    item: HistoryListItem
    request: QueryRequest
    response: QueryResponse


class BaseHistoryStore(ABC):
    """Abstract port for query history persistence."""

    @abstractmethod
    def append(self, request: QueryRequest, response: QueryResponse) -> HistoryListItem:
        """Persist one finished query and return its summary row."""

    @abstractmethod
    def list(self, *, limit: int = 20, offset: int = 0) -> list[HistoryListItem]:
        """Return summaries ordered newest-first."""

    @abstractmethod
    def get(self, record_id: str) -> Optional[HistoryDetail]:
        """Return one full record, or ``None`` when the id is unknown."""

    @abstractmethod
    def clear(self) -> int:
        """Delete every record and return the number removed."""

    @abstractmethod
    def prune(self, keep: int) -> int:
        """Keep only the newest ``keep`` records and return the number removed."""
