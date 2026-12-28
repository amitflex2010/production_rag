"""What the search evaluation counts as meeting stories 3.1 and 3.2."""

import pytest

from app.services.search_eval import Report


def report(top5: int, top20: int) -> Report:
    found = Report(answerable=36)
    found.hits["combined"] = {5: top5, 20: top20}
    return found


# Of 36 questions, 85% is 31 and 90% is 33.
@pytest.mark.parametrize(
    ("top5", "top20", "passes"),
    [(31, 33, True), (30, 36, False), (36, 32, False)],
    ids=["both targets met", "top 5 missed", "top 20 missed"],
)
def test_both_targets_must_be_met(top5: int, top20: int, passes: bool) -> None:
    assert report(top5, top20).passed() is passes


def test_a_leak_fails_even_with_perfect_search() -> None:
    found = report(36, 36)
    found.leaks.append("q45")

    assert not found.passed()
