"""Local OpenAI-compatible fake server for offline end-to-end tests.

It implements `POST /v1/chat/completions` and replays the same deterministic weak/strong
behaviour used by `SimulatedTierAdapter`. This lets CI exercise the *real* OpenAI SDK path
(`OpenAILLMAdapter`) without an API key or external network.

Run:
    python -m backend.tests.eval.fake_openai_server --port 8765
    # in another shell:
    OPENAI_API_KEY=test OPENAI_BASE_URL=http://127.0.0.1:8765/v1 \
    python -m backend.tests.eval.adaptive_runner --llm real \
        --weak-model fake-weak --strong-model fake-strong --dataset ecommerce
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from backend.tests.eval.cascade_pilot import HARD_CASES, SEMANTIC_VARIANTS
from backend.tests.eval.cases import load_ecommerce_cases

_QUESTION_RE = re.compile(r"User Question:\n(.*?)\n\nSQL:", re.S)
_REPAIR_QUESTION_RE = re.compile(r"Original User Question:\n(.*?)\n\nFailed SQL:", re.S)
_DEFAULT_BENCHMARK = Path(__file__).resolve().parent / "benchmark.json"


class FakeOpenAIHandler(BaseHTTPRequestHandler):
    cases = load_ecommerce_cases(_DEFAULT_BENCHMARK)
    by_question = {case.question: case for case in cases}
    profile = "invalid"
    sample_counter: dict[str, int] = {}

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        model = str(body.get("model") or "")
        messages = body.get("messages") or []
        user_prompt = ""
        system_prompt = ""
        for message in messages:
            if message.get("role") == "user":
                user_prompt = str(message.get("content") or "")
            elif message.get("role") == "system":
                system_prompt = str(message.get("content") or "")
        if "Failed SQL:" in user_prompt:
            content = self._repair(user_prompt, model)
        else:
            content = self._generate(user_prompt, model)
        prompt_words = max(16, len((system_prompt + user_prompt).split()))
        completion_words = max(6, len(content.split()))
        payload = {
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
            "usage": {
                "prompt_tokens": prompt_words,
                "completion_tokens": completion_words,
                "total_tokens": prompt_words + completion_words,
            },
        }
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    @classmethod
    def _case(cls, question: str):
        return cls.by_question.get(question.strip())

    @classmethod
    def _generate(cls, user_prompt: str, model: str) -> str:
        match = _QUESTION_RE.search(user_prompt)
        case = cls._case(match.group(1) if match else "")
        if case is None:
            return "SELECT 1 AS value;"
        if "strong" in model or case.id not in HARD_CASES:
            return case.gold_sql
        if cls.profile == "invalid":
            return f"SELECT * FROM missing_table_{case.id};"
        variants = SEMANTIC_VARIANTS.get(case.id)
        if not variants:
            return case.gold_sql
        index = cls.sample_counter.get(case.id, 0)
        cls.sample_counter[case.id] = index + 1
        return variants[index % len(variants)]

    @classmethod
    def _repair(cls, user_prompt: str, model: str) -> str:
        match = _REPAIR_QUESTION_RE.search(user_prompt)
        case = cls._case(match.group(1) if match else "")
        if case is None:
            return "UNREPAIRABLE"
        if "strong" in model:
            return case.gold_sql
        if cls.profile == "invalid" and case.id in HARD_CASES:
            return case.gold_sql
        return "UNREPAIRABLE"


def start_server(port: int = 0, *, profile: str = "invalid") -> tuple[ThreadingHTTPServer, str]:
    FakeOpenAIHandler.profile = profile
    FakeOpenAIHandler.sample_counter.clear()
    server = ThreadingHTTPServer(("127.0.0.1", port), FakeOpenAIHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--profile", choices=["invalid", "semantic"], default="invalid")
    args = parser.parse_args()
    server, base_url = start_server(args.port, profile=args.profile)
    print(f"fake OpenAI server: {base_url} (profile={args.profile})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()