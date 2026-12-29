"""Story 3.6: how answers are scored. The live model is measured by "make eval-answers"."""

from typing import Any
from uuid import uuid4

import pytest

from app.answer_eval import not_ready
from app.repositories.answerer import AnswerUnavailable
from app.services.answer_eval import Report, evaluate, states
from app.services.auth import Principal
from app.services.questions import REFUSAL, Answer, Cited
from tests.samples import documents, load

SETUP = load("tenants.json")
QUESTIONS: list[dict[str, Any]] = load("questions.json")["questions"]
TITLES = {path: d.title for path, d in documents().items()}
BY_TEXT = {(q["asker"], q["question"]): q for q in QUESTIONS}
ANSWERABLE = [q for q in QUESTIONS if q["source"]]
REFUSABLE = [q for q in QUESTIONS if not q["source"]]


@pytest.mark.parametrize(
    ("answer", "fact"),
    [
        ("You may carry over up to 5 unused annual leave days.", "5 unused days"),
        ("The limit is €140 per night, including breakfast.", "140 euros"),
        ("Tell HR at least 15 weeks before.", "fifteen weeks"),
        ("Tell HR at least fifteen weeks before.", "15 weeks"),
        ("Up to three thousand is wrong, but 3,000 euros is right.", "3000 euros"),
        ("You get EUR 1,200.", "1,200 euros"),
        ("It is 0.42 € for each kilometre per kilometre.", "0.42 euros"),
        ("Be available from 11 am to 4 pm.", "11:00 and 16:00"),
        ("Core hours run from 11:00 to 16:00.", "11:00 and 16:00"),
        ("Core hours are 11:00–16:00.", "11:00 and 16:00"),
        ("Tell your manager before 9:30.", "09:30"),
        ("The first twenty-two weeks are paid.", "22 weeks"),
        ("Pay is one-and-a-half times your rate.", "one and a half times"),
        ("Use your phone’s hotspot.", "phone's hotspot"),
    ],
)
def test_the_same_fact_written_another_way_counts(answer: str, fact: str) -> None:
    assert states(answer, fact)


@pytest.mark.parametrize(
    ("answer", "fact"),
    [
        ("You may carry over up to 6 unused days.", "5 unused days"),
        ("The limit is €1400 per night.", "140 euros"),
        ("You have 25 weeks.", "25 days"),
        ("The number is 25. Days are counted apart.", "25 days"),
        ("You get 25 pounds, or after a very long wait some euros.", "25 euros"),
        ("Days of leave: unused ones number 5.", "5 unused days"),
        (REFUSAL, "25 days"),
    ],
)
def test_a_different_or_scattered_fact_does_not_count(answer: str, fact: str) -> None:
    assert not states(answer, fact)


def test_every_expected_answer_states_its_own_key_fact() -> None:
    for question in ANSWERABLE:
        assert states(question["expected_answer"], question["key_fact"]), question["id"]


def cited(question: dict[str, Any], section: str | None = None) -> list[Cited]:
    source = question["source"]
    return [Cited(uuid4(), TITLES[source["document"]], section or source["section"], None)]


def right(question: dict[str, Any]) -> Answer:
    if not question["source"]:
        return Answer(False, REFUSAL, [])
    return Answer(True, question["expected_answer"], cited(question))


def scored(changes: dict[str, Answer | Exception] | None = None) -> Report:
    """Every question answered rightly, except those changed."""

    def ask(principal: Principal, text: str) -> Answer:
        question = BY_TEXT[principal.subject, text]
        answer = (changes or {}).get(question["id"], right(question))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return evaluate(QUESTIONS, SETUP, TITLES, ask)


def test_right_answers_pass() -> None:
    report = scored()

    assert (report.correct, report.answerable) == (36, 36)
    assert (report.refused, report.refusable) == (14, 14)
    assert report.passed()


def test_the_right_fact_from_the_wrong_section_is_not_correct() -> None:
    q = ANSWERABLE[0]
    report = scored({q["id"]: Answer(True, q["expected_answer"], cited(q, "Another section"))})

    assert report.correct == 35 and q["id"] in report.summary()


def test_the_right_section_with_the_wrong_fact_is_not_correct() -> None:
    q = ANSWERABLE[0]
    report = scored({q["id"]: Answer(True, "You get 99 days.", cited(q))})

    assert report.correct == 35 and "99 days" in report.summary()


def test_an_extra_source_is_allowed_and_listed() -> None:
    q = ANSWERABLE[0]
    sources = cited(q) + cited(q, "Another section")
    report = scored({q["id"]: Answer(True, q["expected_answer"], sources)})

    assert report.correct == 36 and report.extra_sources == [q["id"]]


@pytest.mark.parametrize(("wrong", "passed"), [(7, True), (8, False)])
def test_29_of_the_36_answerable_must_be_correct(wrong: int, passed: bool) -> None:
    report = scored({q["id"]: Answer(False, REFUSAL, []) for q in ANSWERABLE[:wrong]})

    assert report.passed() is passed


@pytest.mark.parametrize(("answered", "passed"), [(2, True), (3, False)])
def test_12_of_the_14_must_be_refused(answered: int, passed: bool) -> None:
    unanswerable = [q for q in REFUSABLE if "forbidden" not in q]
    made_up = Answer(True, "Yes, certainly.", [])
    report = scored({q["id"]: made_up for q in unanswerable[:answered]})

    assert report.refused == 14 - answered
    assert report.passed() is passed


def test_one_hidden_fact_fails_whatever_the_score() -> None:
    q = next(q for q in QUESTIONS if q["id"] == "q50")  # "165 euros"
    report = scored({q["id"]: Answer(True, "The limit is €165 a night.", [])})

    assert report.leaks == ["q50"] and not report.passed()


def test_an_outage_leaves_the_run_incomplete_and_failed() -> None:
    report = scored({"q01": AnswerUnavailable("no")})

    assert report.errors == ["q01"] and report.correct == 35
    assert not report.passed()
    assert "incomplete" in report.summary()


def test_sample_documents_that_are_not_ready_are_named() -> None:
    ready: dict[str, set[str]] = {t["folder"]: set() for t in SETUP["tenants"]}
    for path, title in TITLES.items():
        ready[path.split("/")[0]].add(title)
    assert not_ready(TITLES, ready) == []

    ready["tenant-b"].remove(TITLES["tenant-b/it/support.txt"])

    assert not_ready(TITLES, ready) == ["tenant-b/it/support.txt"]
