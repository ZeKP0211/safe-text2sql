"""Regression: the real OpenAI SDK path works against a local compatible server."""

from __future__ import annotations

from pathlib import Path

from backend.adapters.llm import OpenAILLMAdapter
from backend.tests.eval.cases import load_ecommerce_cases
from backend.tests.eval.fake_openai_server import start_server


def test_openai_sdk_path_against_fake_server() -> None:
    server, base_url = start_server(port=0, profile="invalid")
    try:
        case = load_ecommerce_cases(Path(__file__).resolve().parent / "benchmark.json")[0]
        adapter = OpenAILLMAdapter(
            model="fake-strong",
            api_key="test-key",
            base_url=base_url,
            max_network_retries=0,
        )
        response = adapter.generate(
            "You are a SQL generator.",
            f"User Question:\n{case.question}\n\nSQL:",
        )
        assert response.content == case.gold_sql
        assert response.usage.total_tokens > 0
    finally:
        server.shutdown()
        server.server_close()