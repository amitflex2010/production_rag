"""Scores the answers to the sample questions (story 3.6).

An answer is correct if it states the key fact and cites the expected section. Facts are matched
by a fixed rule, not by a second model: numbers, money and times are written one way, and the
fact's words must appear in order, close together, in one sentence. A rewording can be marked
wrong, and a negated fact ("not 25 days") is marked right; every miss is printed to be read.
"""

import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.repositories.answerer import AnswerUnavailable
from app.repositories.embedder import EmbeddingRejected, EmbeddingUnavailable
from app.services.auth import Principal
from app.services.questions import Answer
from app.services.search import SearchFailed

# Of the answerable questions, and of those that should be refused.
TARGET = 0.8
# How many other words may stand between two words of a fact.
GAP = 3

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBERS = {word: n for n, word in enumerate(_ONES)} | {
    word: 10 * n for n, word in enumerate(_TENS, 2)
}
_COMPOUND = re.compile(rf"\b({'|'.join(_TENS)}) ({'|'.join(_ONES[1:10])})\b")
_WORD = re.compile(rf"\b({'|'.join(_NUMBERS)})\b")
_AMOUNT = r"\d+(?:\.\d+)?"
_RANGE = re.compile(r"(\d\d:\d\d) ?(?:to|until|–) ?(?=\d\d:\d\d)")


def _clock(match: re.Match[str]) -> str:
    hour = int(match[1]) % 12 + (12 if match[3] == "p" else 0)
    return f"{hour:02}:{match[2] or '00'}"


def _plain(text: str) -> str:
    """One way of writing numbers, money and times."""
    text = text.lower().replace("’", "'").replace("-", " ")
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    text = _COMPOUND.sub(lambda m: str(_NUMBERS[m[1]] + _NUMBERS[m[2]]), text)
    text = _WORD.sub(lambda m: str(_NUMBERS[m[1]]), text)
    text = re.sub(rf"(?:€|\beur\b) ?({_AMOUNT})", r"\1 euros", text)
    text = re.sub(rf"({_AMOUNT}) ?(?:€|\beur\b|\beuro\b)", r"\1 euros", text)
    text = re.sub(r"\b(\d{1,2})(?::(\d\d))? ?([ap])\.?m\b\.?", _clock, text)
    text = re.sub(r"\b(\d):(\d\d)\b", r"0\1:\2", text)
    # "from 11:00 to 16:00" is the range "11:00 and 16:00".
    return _RANGE.sub(r"\1 and ", text)


def _in_order(wanted: list[str], words: list[str], start: int, reach: int) -> bool:
    if not wanted:
        return True
    return any(
        words[at] == wanted[0] and _in_order(wanted[1:], words, at + 1, GAP + 1)
        for at in range(start, min(start + reach, len(words)))
    )


def states(answer: str, fact: str) -> bool:
    def words(text: str) -> list[str]:
        return re.findall(r"\d+(?:[.:]\d+)*|[a-z']+", text)

    wanted = words(_plain(fact))
    return any(
        _in_order(wanted, sentence, 0, len(sentence))
        for sentence in map(words, re.split(r"(?<=[.!?])\s+|\n", _plain(answer)))
    )


@dataclass
class Report:
    answerable: int = 0
    correct: int = 0
    refusable: int = 0
    refused: int = 0
    leaks: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    extra_sources: list[str] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    seconds: list[float] = field(default_factory=list)

    def passed(self) -> bool:
        return (
            not self.errors
            and not self.leaks
            and self.correct >= TARGET * self.answerable
            and self.refused >= TARGET * self.refusable
        )

    def summary(self) -> str:
        lines = list(self.misses)
        lines += [
            f"Correct with the right source: {self.correct} of {self.answerable} "
            f"(at least {math.ceil(TARGET * self.answerable)})",
            f"Refused as they should be: {self.refused} of {self.refusable} "
            f"(at least {math.ceil(TARGET * self.refusable)})",
            f"Hidden facts in answers: {', '.join(self.leaks) or 'none'}",
            f"Correct, but citing other sections too: {', '.join(self.extra_sources) or 'none'}",
        ]
        if self.seconds:
            ordered = sorted(self.seconds)
            median = ordered[len(ordered) // 2]
            slow = ordered[math.ceil(0.95 * len(ordered)) - 1]
            lines.append(f"Time per question: median {median:.1f} s, 95th percentile {slow:.1f} s")
        if self.errors:
            lines.append(f"The run is incomplete: no answer for {', '.join(self.errors)}")
        lines.append("PASSED" if self.passed() else "FAILED")
        return "\n".join(lines)


def evaluate(
    questions: list[dict[str, Any]],
    setup: dict[str, Any],
    titles: Mapping[str, str],
    ask: Callable[[Principal, str], Answer],
) -> Report:
    """setup is tenants.json; titles maps a sample file to its document title."""
    tenants = {tenant["folder"]: UUID(tenant["id"]) for tenant in setup["tenants"]}
    users = {user["username"]: user for user in setup["users"]}
    report = Report()
    for question in questions:
        source = question["source"]
        if source:
            report.answerable += 1
        else:
            report.refusable += 1
        user = users[question["asker"]]
        principal = Principal(
            subject=question["asker"],
            tenant_id=tenants[user["tenant"]],
            departments=user["departments"],
            roles=[],
        )
        started = time.monotonic()
        try:
            answer = ask(principal, question["question"])
        except (AnswerUnavailable, EmbeddingUnavailable, EmbeddingRejected, SearchFailed):
            report.errors.append(question["id"])
            continue
        report.seconds.append(time.monotonic() - started)
        hidden = question.get("forbidden")
        if hidden and states(answer.answer, hidden["fact"]):
            report.leaks.append(question["id"])
        cited = [(s.title, s.heading) for s in answer.sources]
        if source:
            expected = (titles[source["document"]], source["section"])
            good = (
                answer.answered
                and expected in cited
                and states(answer.answer, question["key_fact"])
            )
            report.correct += good
            if good and len(cited) > 1:
                report.extra_sources.append(question["id"])
        else:
            good = not answer.answered
            report.refused += good
        if not good:
            found = "; ".join(f"{title} / {heading}" for title, heading in cited) or "none"
            report.misses.append(
                f"{question['id']}: {question['question']}\n"
                f"    expected: {question['expected_answer']}\n"
                f"    answered: {answer.answer}\n"
                f"    cited: {found}"
            )
    return report
