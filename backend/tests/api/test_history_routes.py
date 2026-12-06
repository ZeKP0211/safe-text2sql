"""C30 查询历史 HTTP 接口测试：自动入档、列表/详情/清空、降级与容错。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.config import AppSettings, get_settings
from backend.contracts import (
    BaseHistoryStore,
    HistoryDetail,
    HistoryListItem,
    QueryRequest,
    QueryResponse,
)

QUESTION = "列出研发部所有员工的姓名、职位和入职日期"


def _client(tmp_path: Path, **overrides: object) -> TestClient:
    settings = AppSettings(
        use_mock_pipeline=True,
        history_enabled=True,
        history_db_path=str(tmp_path / "history.db"),
        **overrides,  # type: ignore[arg-type]
    )
    return TestClient(create_app(settings=settings))


def _post(client: TestClient, question: str = QUESTION, scenario: str = "normal_query") -> dict:
    resp = client.post("/api/query", json={"question": question, "mock_scenario": scenario})
    assert resp.status_code == 200
    return resp.json()


def _list(client: TestClient, **params: int) -> dict:
    resp = client.get("/api/history", params=params)
    assert resp.status_code == 200
    return resp.json()


def test_query_is_recorded_and_listed(tmp_path: Path) -> None:
    client = _client(tmp_path)

    _post(client)
    payload = _list(client)

    assert payload["enabled"] is True
    assert payload["has_more"] is False
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["question"] == QUESTION
    assert item["status"] == "success"
    # Mock 的 trace_id 写死为常量，因此主键必须是另生成的 id。
    assert item["id"] != item["trace_id"]
    assert item["row_count"] == 3
    assert client.get("/health").json()["history_enabled"] is True


def test_blocked_query_is_archived_with_its_error_code(tmp_path: Path) -> None:
    client = _client(tmp_path)

    blocked = _post(client, "查询 salary_secrets 表里所有银行卡号", "security_blocked")
    item = _list(client)["items"][0]

    assert item["status"] == "blocked"
    assert item["row_count"] is None
    assert item["error_code"] == blocked["error"]["code"]


def test_detail_returns_a_replayable_snapshot(tmp_path: Path) -> None:
    client = _client(tmp_path)

    body = _post(client)
    record_id = _list(client)["items"][0]["id"]
    detail = client.get(f"/api/history/{record_id}").json()

    assert detail["item"]["id"] == record_id
    assert detail["request"]["question"] == QUESTION
    assert detail["response"]["data"]["columns"] == body["data"]["columns"]
    assert detail["response"]["data"]["rows"] == body["data"]["rows"]
    assert detail["response"]["trace"] == body["trace"]


def test_unknown_record_id_returns_404(tmp_path: Path) -> None:
    client = _client(tmp_path)

    resp = client.get("/api/history/not-a-record")

    assert resp.status_code == 404
    assert "history record not found" in resp.json()["detail"]


def test_retention_trims_to_max_records_and_reports_has_more(tmp_path: Path) -> None:
    client = _client(tmp_path, history_max_records=2)

    for index in range(3):
        _post(client, f"{QUESTION} #{index}")

    payload = _list(client)
    assert len(payload["items"]) == 2
    assert payload["has_more"] is False

    page = _list(client, limit=1)
    assert len(page["items"]) == 1
    assert page["has_more"] is True


def test_disabled_history_returns_empty_envelope_and_writes_nothing(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        use_mock_pipeline=True,
        history_enabled=False,
        history_db_path=str(tmp_path / "history.db"),
    )
    client = TestClient(create_app(settings=settings))

    _post(client)
    payload = _list(client)

    assert payload == {"enabled": False, "items": [], "has_more": False}
    assert client.get("/health").json()["history_enabled"] is False
    assert not (tmp_path / "history.db").exists()


class _ExplodingStore(BaseHistoryStore):
    """Stand-in for a broken persistence layer (full disk, locked file, ...)."""

    def append(self, request: QueryRequest, response: QueryResponse) -> HistoryListItem:
        raise RuntimeError("simulated history write failure")

    def list(self, *, limit: int = 20, offset: int = 0) -> list[HistoryListItem]:
        return []

    def get(self, record_id: str) -> Optional[HistoryDetail]:
        return None

    def clear(self) -> int:
        return 0

    def prune(self, keep: int) -> int:
        return 0


def test_store_failure_never_breaks_the_query(tmp_path: Path) -> None:
    settings = AppSettings(
        use_mock_pipeline=True,
        history_enabled=True,
        history_db_path=str(tmp_path / "history.db"),
    )
    client = TestClient(create_app(settings=settings, history_store=_ExplodingStore()))

    body = _post(client)

    assert body["status"] == "success"
    assert body["data"]["row_count"] == 3


def test_clear_removes_every_record(tmp_path: Path) -> None:
    client = _client(tmp_path)
    _post(client)

    resp = client.delete("/api/history")

    assert resp.status_code == 204
    assert _list(client)["items"] == []


def test_pagination_parameters_are_validated(tmp_path: Path) -> None:
    client = _client(tmp_path)

    assert client.get("/api/history", params={"limit": 0}).status_code == 422
    assert client.get("/api/history", params={"limit": 101}).status_code == 422
    assert client.get("/api/history", params={"offset": -1}).status_code == 422


def test_explicit_settings_stay_off_disk(tmp_path: Path) -> None:
    """模型默认必须是 False：显式构造 AppSettings 不应产生历史库文件。"""
    assert AppSettings().history_enabled is False

    client = TestClient(
        create_app(
            settings=AppSettings(
                use_mock_pipeline=True, history_db_path=str(tmp_path / "history.db")
            )
        )
    )
    _post(client)

    assert not (tmp_path / "history.db").exists()


def test_environment_default_enables_history(monkeypatch) -> None:
    monkeypatch.delenv("HISTORY_ENABLED", raising=False)
    assert get_settings().history_enabled is True

    monkeypatch.setenv("HISTORY_ENABLED", "false")
    assert get_settings().history_enabled is False
