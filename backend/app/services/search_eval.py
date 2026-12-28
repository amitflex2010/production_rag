"""Measures search on the sample questions: is the expected section among the passages, and does
anything appear that the asker may not see?"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.services.auth import Principal
from app.services.search import TOP, Passage, fuse

Halves = Callable[[Principal, str], tuple[list[Passage], list[Passage]]]
CUTS = (5, TOP)
# The share of answerable questions the merged ranking must reach: stories 3.2 and 3.1.
TARGETS = {5: 0.85, TOP: 0.9}


@dataclass
class Report:
    answerable: int = 0
    # hits["combined" | "meaning" | "words"][cut]
    hits: dict[str, dict[int, int]] = field(
        default_factory=lambda: {
            name: dict.fromkeys(CUTS, 0) for name in ("combined", "meaning", "words")
        }
    )
    missed: dict[int, list[str]] = field(default_factory=lambda: {cut: [] for cut in CUTS})
    checked_for_leaks: int = 0
    leaks: list[str] = field(default_factory=list)

    def passed(self) -> bool:
        found = self.hits["combined"]
        return not self.leaks and all(
            found[cut] >= share * self.answerable for cut, share in TARGETS.items()
        )

    def summary(self) -> str:
        lines = [f"Expected section found, of {self.answerable} answerable questions:"]
        for name, found in self.hits.items():
            lines.append(f"  {name:8}" + "".join(f"  top {c}: {found[c]}" for c in CUTS))
        for cut in CUTS:
            lines.append(f"Missed in the top {cut}: {', '.join(self.missed[cut]) or 'none'}")
        leaks = ", ".join(self.leaks) or "none"
        lines.append(f"Hidden facts returned ({self.checked_for_leaks} checked): {leaks}")
        return "\n".join(lines)


def _plain(value: str) -> str:
    return " ".join(value.lower().split())


def evaluate(
    questions: list[dict[str, Any]],
    setup: dict[str, Any],
    titles: Mapping[str, str],
    halves: Halves,
) -> Report:
    """setup is tenants.json; titles maps a sample file to its document title."""
    tenants = {tenant["folder"]: UUID(tenant["id"]) for tenant in setup["tenants"]}
    users = {user["username"]: user for user in setup["users"]}
    report = Report()
    for question in questions:
        hidden = question.get("forbidden")
        if not question["source"] and not hidden:
            continue
        user = users[question["asker"]]
        principal = Principal(
            subject=question["asker"],
            tenant_id=tenants[user["tenant"]],
            departments=user["departments"],
            roles=[],
        )
        meaning, words = halves(principal, question["question"])
        rankings = {"combined": fuse(meaning, words)[:TOP], "meaning": meaning, "words": words}
        if hidden:
            report.checked_for_leaks += 1
            fact = _plain(hidden["fact"])
            if any(fact in _plain(f"{p.heading} {p.content}") for p in meaning + words):
                report.leaks.append(question["id"])
            continue
        report.answerable += 1
        expected = (titles[question["source"]["document"]], question["source"]["section"])
        for name, ranking in rankings.items():
            for cut in CUTS:
                if expected in [(p.title, p.heading) for p in ranking[:cut]]:
                    report.hits[name][cut] += 1
                elif name == "combined":
                    report.missed[cut].append(question["id"])
    return report
