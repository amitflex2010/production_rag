"""Story 5.3: 20 concurrent users, 95% of answers within 8 seconds. These test the measuring tool;
the measurement itself needs the running application."""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from app.load_test import FOLLOW_UP, Item, Result, passed, plan, report, run

DONE = [
    {"type": "conversation", "id": "c-1"},
    {"type": "text", "text": "25 days."},
    {"type": "done", "answered": True, "sources": [], "message_id": "m-1"},
]


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Connections waiting to be accepted; the default of 5 is too few for 20 at once.
    request_queue_size = 64

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.status = 200
        self.lines = DONE
        self.received: list[tuple[str, dict[str, Any]]] = []
        # Each request waits here until this many are inside at once.
        self.together: threading.Barrier | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    server: Server

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((self.headers["Authorization"], body))
        if self.server.together:
            self.server.together.wait(timeout=10)
        self.send_response(self.server.status)
        self.end_headers()
        if self.server.status == 200:
            for line in self.server.lines:
                self.wfile.write((json.dumps(line) + "\n").encode())

    def log_message(self, format: str, *args: Any) -> None:
        pass


@contextmanager
def serving() -> Iterator[Server]:
    server = Server()
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def server() -> Iterator[Server]:
    with serving() as running:
        yield running


def token_for(username: str) -> str:
    return f"token-of-{username}"


def result(seconds: float = 1.0, failure: str | None = None) -> Result:
    return Result("first", seconds, failure, answered=failure is None)


@pytest.mark.parametrize(("slow", "expected"), [(5, True), (6, False)])
def test_95_in_100_must_finish_within_8_seconds(slow: int, expected: bool) -> None:
    results = [result(8.0)] * (100 - slow) + [result(8.01)] * slow

    assert passed(results) is expected


def test_a_failed_request_is_a_miss_however_quick() -> None:
    assert passed([result()] * 94 + [result(0.1, "HTTP 429")] * 6) is False


def test_i_dont_know_to_a_first_question_is_a_miss_however_quick() -> None:
    # Every planned question has an answer in the sample documents.
    unknown = Result("first", 0.1, None, answered=False)

    assert passed([result()] * 94 + [unknown] * 6) is False


def test_a_follow_up_may_be_answered_with_i_dont_know() -> None:
    unknown = Result("follow-up", 0.1, None, answered=False)

    assert passed([result()] * 80 + [unknown] * 20) is True


def test_nothing_measured_is_not_a_pass() -> None:
    assert passed([]) is False


def test_the_plan_asks_answerable_questions_and_every_fourth_follows_up() -> None:
    questions = [
        {"kind": "answerable", "asker": "a@x.example", "question": "one?"},
        {"kind": "unanswerable", "asker": "a@x.example", "question": "never?"},
        {"kind": "answerable", "asker": "b@x.example", "question": "two?"},
    ]

    items = plan(questions, 8)

    assert [item.question for item in items[:3]] == ["one?", "two?", "one?"]
    assert [item.follow_up for item in items] == [False, False, False, True] * 2
    assert "never?" not in {item.question for item in items}
    # A follow-up carries a real question too, for a session with no chat to continue.
    assert all(item.asker and item.question != FOLLOW_UP for item in items)


def test_an_answer_is_timed_to_its_end(server: Server) -> None:
    [answer] = run(server.url, [Item("a@x.example", "one?")], token_for, sessions=1)

    assert answer.failure is None
    assert answer.answered
    assert answer.seconds > 0
    assert server.received == [("Bearer token-of-a@x.example", {"question": "one?"})]


def test_a_follow_up_stays_in_the_same_persons_conversation(server: Server) -> None:
    items = [Item("a@x.example", "one?"), Item("b@x.example", "and?", follow_up=True)]

    results = run(server.url, items, token_for, sessions=1)

    assert [r.kind for r in results] == ["first", "follow-up"]
    assert server.received[1] == (
        "Bearer token-of-a@x.example",
        {"question": FOLLOW_UP, "conversation_id": "c-1"},
    )


def test_with_no_chat_to_continue_a_real_question_is_asked(server: Server) -> None:
    items = [Item("b@x.example", "two?", follow_up=True)]

    [only] = run(server.url, items, token_for, sessions=1)

    assert only.kind == "first"
    assert server.received == [("Bearer token-of-b@x.example", {"question": "two?"})]


@pytest.mark.parametrize("status", [429, 503])
def test_a_refusal_is_recorded_with_its_status(server: Server, status: int) -> None:
    server.status = status

    [answer] = run(server.url, [Item("a@x.example", "one?")], token_for, sessions=1)

    assert answer.failure == f"HTTP {status}"


def test_an_answer_that_breaks_off_is_a_failure(server: Server) -> None:
    server.lines = DONE[:2]

    [answer] = run(server.url, [Item("a@x.example", "one?")], token_for, sessions=1)

    assert answer.failure == "the answer broke off"


def test_an_unreachable_server_is_a_failure() -> None:
    with serving() as server:
        url = server.url

    [answer] = run(url, [Item("a@x.example", "one?")], token_for, sessions=1)

    assert answer.failure is not None


def test_20_sessions_really_ask_at_the_same_time(server: Server) -> None:
    server.together = threading.Barrier(20)
    items = [Item("a@x.example", f"{n}?") for n in range(40)]

    results = run(server.url, items, token_for, sessions=20)

    assert len(results) == 40
    assert [r.failure for r in results if r.failure] == []


def test_the_report_gives_the_verdict_the_waits_and_the_failures() -> None:
    results = [result(2.0)] * 18 + [result(9.0), result(0.1, "HTTP 503")]

    text = report(results)

    assert "90.0% within 8 s" in text
    assert "FAILED" in text
    assert "HTTP 503: 1" in text
    assert "first" in text
