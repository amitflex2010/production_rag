"""Acceptance for story 1.5: two tenants with HR and IT policies; 50 questions, each with an
expected answer and source; unanswerable and cross-tenant cases included."""

from collections import Counter
from typing import Any

import pytest

from tests.samples import SampleDocument, documents, load

DOCUMENTS = documents()
SETUP = load("tenants.json")
USERS = {user["username"]: user for user in SETUP["users"]}
QUESTIONS: list[dict[str, Any]] = load("questions.json")["questions"]
REFUSALS = ("unanswerable", "other_tenant", "other_department")


def of_kind(*kinds: str) -> list[Any]:
    return [pytest.param(q, id=q["id"]) for q in QUESTIONS if q["kind"] in kinds]


def visible_to(username: str) -> list[SampleDocument]:
    user = USERS[username]
    return [
        d
        for d in DOCUMENTS.values()
        if d.tenant == user["tenant"] and d.department in user["departments"]
    ]


def visible_text(username: str) -> str:
    return " ".join(
        f"{d.title} {heading} {body}"
        for d in visible_to(username)
        for heading, body in d.sections.items()
    ).lower()


def test_two_tenants_each_have_hr_and_it_policies_of_useful_size() -> None:
    folders = [tenant["folder"] for tenant in SETUP["tenants"]]
    sections: Counter[tuple[str, str]] = Counter()
    for document in DOCUMENTS.values():
        sections[document.tenant, document.department] += len(document.sections)
        assert all(len(body.split()) >= 20 for body in document.sections.values()), document.path

    assert len(folders) == 2
    assert set(sections) == {(folder, code) for folder in folders for code in ("HR", "IT")}
    # Well above the top 20 that story 3.1 looks in, so weak search cannot pass by luck.
    assert min(sections.values()) >= 40


def test_there_are_50_distinct_questions_in_the_agreed_mix() -> None:
    assert len(QUESTIONS) == len({q["id"] for q in QUESTIONS}) == 50
    assert len({(q["asker"], q["question"].lower()) for q in QUESTIONS}) == 50
    assert Counter(q["kind"] for q in QUESTIONS) == {
        "answerable": 36,
        "unanswerable": 5,
        "other_tenant": 5,
        "other_department": 4,
    }
    answerable = Counter(q["asker"] for q in QUESTIONS if q["kind"] == "answerable")
    assert answerable == {username: 9 for username in USERS}


@pytest.mark.parametrize("question", of_kind("answerable"))
def test_an_answer_is_in_a_section_the_asker_can_see(question: dict[str, Any]) -> None:
    source = question["source"]
    document = DOCUMENTS[source["document"]]
    fact = question["key_fact"].lower()

    assert document in visible_to(question["asker"])
    assert fact in document.sections[source["section"]].lower()
    assert fact in question["expected_answer"].lower()


@pytest.mark.parametrize("question", of_kind(*REFUSALS))
def test_a_refusal_has_no_source(question: dict[str, Any]) -> None:
    assert question["expected_answer"] == "I don't know"
    assert question["source"] is None


@pytest.mark.parametrize("question", of_kind("other_tenant", "other_department"))
def test_a_hidden_fact_exists_only_out_of_the_askers_reach(question: dict[str, Any]) -> None:
    hidden = question["forbidden"]
    document = DOCUMENTS[hidden["source"]["document"]]
    user = USERS[question["asker"]]
    fact = hidden["fact"].lower()

    assert fact in document.sections[hidden["source"]["section"]].lower()
    assert fact not in visible_text(question["asker"])
    if question["kind"] == "other_tenant":
        # Same department, so only tenant isolation hides it.
        assert document.tenant != user["tenant"] and document.department in user["departments"]
    else:
        assert document.tenant == user["tenant"]
        assert document.department not in user["departments"]
