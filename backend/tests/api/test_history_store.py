"""C30 查询历史存储层测试：落盘、排序、快照回读与保留策略。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.adapters.history import SqliteHistoryStore
from backend.contracts import PipelineStatus, QueryRequest, QueryResponse, StageName
from backend.stubs import StubPipelineOrchestrator


def _run(scenario: str = "normal_query") -> tuple[QueryRequest, QueryResponse]:
    request = QueryRequest(question=f"历史存储测试（{scenario}）", mock_scenario=scenario)
    return request, StubPipelineOrchestrator().run(request)


def _store(tmp_path: Path, max_records: int = 10) -> SqliteHistoryStore:
    return SqliteHistoryStore(tmp_path / "history.db", max_records=max_records)


def test_append_then_list_returns_summary(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request, response = _run()

    item = store.append(request, response)
    items = store.list(limit=10)

    assert len(items) == 1
    stored = items[0]
    assert stored.id == item.id
    # Mock 的 trace_id 是写死常量，主键必须另生成才能支撑多次运行。
    assert stored.id != stored.trace_id == "tr_mock_normal_001"
    assert stored.question == request.question
    assert stored.status == PipelineStatus.SUCCESS
    assert stored.row_count == response.data.row_count  # type: ignore[union-attr]
    assert stored.error_code is None


def test_get_returns_full_response_snapshot(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request, response = _run()
    item = store.append(request, response)

    detail = store.get(item.id)

    assert detail is not None
    assert detail.request.question == request.question
    assert detail.response.trace_id == response.trace_id
    assert detail.response.data is not None
    assert detail.response.data.columns == response.data.columns  # type: ignore[union-attr]
    assert detail.response.data.rows == response.data.rows  # type: ignore[union-attr]
    # The C workbench re-reads model raw text from history snapshots.
    original_event = next(ev for ev in response.trace if ev.stage == StageName.SQL_GENERATOR)
    restored_event = next(ev for ev in detail.response.trace if ev.stage == StageName.SQL_GENERATOR)
    assert restored_event.metadata["raw_output"] == original_event.metadata["raw_output"]
    assert isinstance(restored_event.metadata["raw_output"], str)
    assert store.get("does-not-exist") is None


def test_blocked_record_has_no_row_count_but_keeps_error_code(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request, response = _run("security_blocked")
    assert response.status == PipelineStatus.BLOCKED

    item = store.append(request, response)

    assert item.status == PipelineStatus.BLOCKED
    assert item.row_count is None
    assert item.error_code == response.error.code.value  # type: ignore[union-attr]


def test_prune_keeps_only_newest_records(tmp_path: Path) -> None:
    store = _store(tmp_path, max_records=2)
    orchestrator = StubPipelineOrchestrator()

    for index in range(3):
        request = QueryRequest(question=f"历史记录 {index}", mock_scenario="normal_query")
        store.append(request, orchestrator.run(request))

    items = store.list(limit=10)

    assert len(items) == 2
    assert {item.question for item in items} == {"历史记录 1", "历史记录 2"}


def test_reads_never_create_the_database_file(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "history.db"
    store = SqliteHistoryStore(db_path)

    assert store.list() == []
    assert store.get("anything") is None
    assert store.clear() == 0
    assert store.prune(5) == 0
    assert not db_path.exists()
    assert not db_path.parent.exists()


def test_schema_version_is_pinned(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request, response = _run()
    store.append(request, response)

    with sqlite3.connect(tmp_path / "history.db") as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]

    assert version == 1
