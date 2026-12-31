"""Development only: 20 people ask the sample questions at once, through the web server.

Passes if 95% of all questions are answered in full within 8 seconds. A failed request is a miss,
and so is "I don't know" to a new question, since every one asked has an answer in the samples.
The questions go to the live models and are saved in the sample users' chats.
Usage: python -m app.load_test <samples folder> [questions, default 200], with API_URL,
AUTH_ISSUER and SAMPLE_USER_PASSWORD set. Raise the per-person question limit first.
"""

import http.client
import itertools
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.upload_samples import password_token

SESSIONS = 20
QUESTIONS = 200
LIMIT_SECONDS = 8.0
REQUIRED_SHARE = 0.95
# Every fourth question continues the chat, which adds a call to rewrite it.
FOLLOW_EVERY = 4
FOLLOW_UP = "Can you tell me more about that?"
# A token lasts five minutes.
TOKEN_SECONDS = 200


@dataclass(frozen=True)
class Item:
    asker: str
    question: str
    # Continue the session's last chat instead, when it has one.
    follow_up: bool = False


@dataclass(frozen=True)
class Result:
    kind: str
    seconds: float
    # None: the whole answer arrived.
    failure: str | None
    # False also when the reply was "I don't know".
    answered: bool = False


def plan(questions: Sequence[dict[str, Any]], total: int) -> list[Item]:
    answerable = itertools.cycle([q for q in questions if q["kind"] == "answerable"])
    items = []
    for number in range(total):
        question = next(answerable)
        follow_up = number % FOLLOW_EVERY == FOLLOW_EVERY - 1
        items.append(Item(question["asker"], question["question"], follow_up))
    return items


def ask_once(
    url: str, token: str, question: str, conversation: str | None, kind: str
) -> tuple[Result, str | None]:
    """Timed from sending to the line that ends the answer. Returns the conversation too."""
    body: dict[str, str] = {"question": question}
    if conversation:
        body["conversation_id"] = conversation
    request = urllib.request.Request(
        url + "/questions/stream",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    started = time.monotonic()

    def failed(reason: str) -> tuple[Result, str | None]:
        return Result(kind, time.monotonic() - started, reason), None

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            for line in response:
                event = json.loads(line)
                if event["type"] == "conversation":
                    conversation = str(event["id"])
                elif event["type"] == "done":
                    seconds = time.monotonic() - started
                    return Result(kind, seconds, None, bool(event["answered"])), conversation
    except urllib.error.HTTPError as error:
        return failed(f"HTTP {error.code}")
    except (OSError, http.client.HTTPException, ValueError) as error:
        return failed(type(error).__name__)
    return failed("the answer broke off")


def run(
    url: str, items: Sequence[Item], token_for: Callable[[str], str], *, sessions: int
) -> list[Result]:
    """Each session asks the next question as soon as its last one is answered."""
    waiting = iter(items)
    taking = threading.Lock()
    results: list[Result] = []

    def session() -> None:
        owner, conversation = "", None
        while True:
            with taking:
                item = next(waiting, None)
            if item is None:
                return
            follows = item.follow_up and conversation is not None
            # A follow-up is asked by whoever owns the chat. With none, the item's own question is.
            asker = owner if follows else item.asker
            try:
                token = token_for(asker)
            except (OSError, ValueError, KeyError) as error:
                results.append(Result("first", 0, f"no sign-in ({type(error).__name__})"))
                continue
            result, conversation = ask_once(
                url,
                token,
                FOLLOW_UP if follows else item.question,
                conversation if follows else None,
                "follow-up" if follows else "first",
            )
            owner = asker
            results.append(result)

    threads = [threading.Thread(target=session) for _ in range(sessions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def _share(results: Sequence[Result]) -> float:
    quick = sum(
        r.failure is None and r.seconds <= LIMIT_SECONDS and (r.answered or r.kind != "first")
        for r in results
    )
    return quick / len(results) if results else 0.0


def passed(results: Sequence[Result]) -> bool:
    return bool(results) and _share(results) >= REQUIRED_SHARE


def _percentile(values: Sequence[float], share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def report(results: Sequence[Result]) -> str:
    lines = [
        f"{'PASSED' if passed(results) else 'FAILED'}: {_share(results):.1%} within "
        f"{LIMIT_SECONDS:.0f} s ({REQUIRED_SHARE:.0%} needed), {len(results)} questions",
        "",
        "question    count  no answer  median s  95% s  slowest s",
    ]
    for kind in ("first", "follow-up"):
        done = [r for r in results if r.kind == kind and r.failure is None]
        if not done:
            continue
        waits = [r.seconds for r in done]
        unanswered = sum(not r.answered for r in done)
        lines.append(
            f"{kind:<10}  {len(done):>5}  {unanswered:>9}  {_percentile(waits, 0.5):>8.1f}  "
            f"{_percentile(waits, 0.95):>5.1f}  {max(waits):>9.1f}"
        )
    failures = Counter(r.failure for r in results if r.failure)
    if failures:
        lines += ["", "Failed:"] + [f"  {name}: {count}" for name, count in failures.items()]
    return "\n".join(lines)


def main() -> None:
    folder = Path(sys.argv[1])
    total = int(sys.argv[2]) if len(sys.argv) > 2 else QUESTIONS
    questions = json.loads((folder / "questions.json").read_text(encoding="utf-8"))["questions"]
    url, issuer = os.environ["API_URL"], os.environ["AUTH_ISSUER"]
    password = os.environ["SAMPLE_USER_PASSWORD"]
    tokens: dict[str, tuple[float, str]] = {}
    signing_in = threading.Lock()

    def token_for(username: str) -> str:
        with signing_in:
            made, token = tokens.get(username, (0.0, ""))
            if not token or time.monotonic() - made > TOKEN_SECONDS:
                token = password_token(issuer, username, password)
                tokens[username] = (time.monotonic(), token)
            return token

    results = run(url, plan(questions, total), token_for, sessions=SESSIONS)
    print(report(results))
    sys.exit(0 if passed(results) else 1)


if __name__ == "__main__":
    main()
