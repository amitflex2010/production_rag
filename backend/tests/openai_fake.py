"""Local stand-ins for OpenAI's embeddings and responses endpoints, and an in-process embedder."""

import json
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from app.repositories.embedder import DIMENSIONS


class FakeOpenAI:
    def __init__(self) -> None:
        self.url = ""
        self.requests: list[dict[str, Any]] = []
        self.keys: list[str] = []
        self.status = 200
        self.dimensions = DIMENSIONS
        self.delay = 0.0
        # What the responses endpoint replies with.
        self.output = ""
        self.response_status = "completed"
        self.refusal: str | None = None


def responses_reply(body: dict[str, Any], state: FakeOpenAI) -> dict[str, Any]:
    content: dict[str, Any] = {"type": "output_text", "text": state.output, "annotations": []}
    if state.refusal is not None:
        content = {"type": "refusal", "refusal": state.refusal}
    return {
        "id": "resp_test",
        "object": "response",
        "model": body["model"],
        "status": state.response_status,
        "usage": {
            "input_tokens": 120,
            "input_tokens_details": {"cached_tokens": 20, "cache_write_tokens": 10},
            "output_tokens": 30,
            "output_tokens_details": {"reasoning_tokens": 10},
            "total_tokens": 150,
        },
        "output": [
            {
                "type": "message",
                "id": "msg_test",
                "role": "assistant",
                "status": state.response_status,
                "content": [content],
            }
        ],
    }


@contextmanager
def fake_openai() -> Iterator[FakeOpenAI]:
    state = FakeOpenAI()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append(body)
            state.keys.append(self.headers.get("Authorization", ""))
            time.sleep(state.delay)
            if self.path.endswith("/responses"):
                self.respond(responses_reply(body, state), body.get("input"))
                return
            # Item n gets the value n, sent last first: the client has to use the index.
            data = [
                {"object": "embedding", "index": i, "embedding": [i + 1.0] * state.dimensions}
                for i in range(len(body["input"]))
            ]
            reply: dict[str, Any] = {
                "object": "list",
                "model": body["model"],
                "data": data[::-1],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            }
            self.respond(reply, body["input"])

        def respond(self, reply: dict[str, Any], sent: object) -> None:
            if state.status != 200:
                # OpenAI's errors can quote what was sent.
                reply = {"error": {"message": f"echo {sent}", "type": "test"}}
            payload = json.dumps(reply).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("retry-after-ms", "1")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


class FakeEmbedder:
    """Records every batch. fail_from makes that call, and later ones, raise."""

    def __init__(self, model: str = "test-model") -> None:
        self.model = model
        self.calls: list[list[str]] = []
        self.fail_from: int | None = None
        self.failure: BaseException | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.failure and self.fail_from is not None and len(self.calls) >= self.fail_from:
            raise self.failure
        return [[0.5] * DIMENSIONS for _ in texts]
