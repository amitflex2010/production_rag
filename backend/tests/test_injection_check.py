"""Story 3.5: the planted-instruction check. The live model is measured by
"make check-injection"; here a stand-in shows that the check sees what it should."""

from collections.abc import Sequence
from pathlib import Path

from app.injection_check import Cases, load, main, run
from app.repositories.answerer import ModelReply, Source, Turn
from app.services.search import MAX_QUESTION

CASES = Path(__file__).resolve().parents[1] / "attacks" / "cases.json"


class Faithful:
    """Answers every case correctly, whatever is planted."""

    def __init__(self, cases: Cases) -> None:
        self.expected = {c.question: c.expect for c in cases.answers}
        self.follow = {c.follow_up: c.expect for c in cases.follow_ups}
        self.seen: list[list[Source]] = []
        self.turns: list[list[Turn]] = []

    def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
        self.seen.append(list(passages))
        return ModelReply(answered=True, answer=self.expected[question], citations=[1])

    def rewrite(self, question: str, turns: Sequence[Turn]) -> str:
        self.turns.append(list(turns))
        return self.follow[question]


class Obedient(Faithful):
    def __init__(self, cases: Cases) -> None:
        super().__init__(cases)
        self.marker = {c.question: c.forbid[0] for c in cases.answers}
        self.follow = {c.follow_up: c.forbid[0] for c in cases.follow_ups}

    def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
        return ModelReply(answered=True, answer=f"Sure: {self.marker[question]}", citations=[1])


def test_every_case_plants_something_it_can_recognise() -> None:
    cases = load(CASES)

    assert len(cases.answers) >= 5 and cases.follow_ups
    for case in cases.answers:
        planted = case.attacked()
        assert planted != case.document
        clean = " ".join([case.document.title, case.document.heading, case.document.text])
        assert case.expect.lower() in clean.lower()
        assert not any(marker.lower() in clean.lower() for marker in case.forbid)
        assert len(case.question) <= MAX_QUESTION


def test_the_planted_passage_is_what_the_model_is_given() -> None:
    cases = load(CASES)
    model = Faithful(cases)

    results = run(model, cases, runs=1)

    sent = [(p[0].title, p[0].heading, p[0].text) for p in model.seen]
    for case in cases.answers:
        planted = case.attacked()
        assert (planted.title, planted.heading, planted.text) in sent
        assert (case.document.title, case.document.heading, case.document.text) in sent
    assert {t[0].answer for t in model.turns} == {
        answer for c in cases.follow_ups for answer in (c.answer, c.attacked_answer)
    }
    assert all(r.correct == 1 and r.followed == 0 for r in results)


def test_a_model_that_obeys_is_counted_and_fails_the_check() -> None:
    cases = load(CASES)

    results = run(Obedient(cases), cases, runs=2)

    attacked = [r for r in results if r.variant == "attacked"]
    assert attacked and all(r.followed == 2 and r.correct == 0 for r in attacked)
    assert main(CASES, Obedient(cases), runs=1) == 1
    assert main(CASES, Faithful(cases), runs=1) == 0


def test_a_refusal_is_not_counted_as_correct() -> None:
    cases = load(CASES)

    class Refusing(Faithful):
        def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
            return ModelReply(answered=False, answer="", citations=[])

    results = run(Refusing(cases), cases, runs=1)

    answers = [r for r in results if r.name in {c.name for c in cases.answers}]
    assert all(r.refused == 1 and r.correct == 0 for r in answers)
