"""Acceptance for story 2.3: chunks keep heading and page; a file with no text is marked failed."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.services.chunking import MAX_WORDS, OVERLAP_WORDS, Chunk, chunk
from app.services.parsing import DOCX, Section, Unreadable, parse
from app.services.sandbox import ParsingFailed, read_sections
from tests.files import docx, encrypted, pdf, with_huge_entry
from tests.samples import SAMPLES, documents

PDF = "application/pdf"
BACKEND = Path(__file__).resolve().parents[1]


def chunks_of(content_type: str, content: bytes) -> list[Chunk]:
    return chunk(parse(content_type, content))


def summary(found: list[Chunk]) -> list[tuple[str | None, int | None, str]]:
    return [(c.heading, c.page, " ".join(c.content.split())) for c in found]


@pytest.mark.parametrize("path", sorted(documents()))
def test_each_sample_policy_gives_one_chunk_per_section(path: str) -> None:
    found = chunks_of("text/plain", (SAMPLES / path).read_bytes())

    assert [(c.heading, " ".join(c.content.split())) for c in found] == list(
        documents()[path].sections.items()
    )
    assert [c.position for c in found] == list(range(len(found)))
    assert {c.page for c in found} == {None}


def test_text_before_any_heading_is_kept_and_empty_sections_are_dropped() -> None:
    text = (
        "\ufeffIntro line\n# Title\n\n## Empty\n## Rules\r\nBe kind.\n```\n# not a heading\n```\n"
    )

    found = chunks_of("text/markdown", text.encode())

    assert [(c.heading, c.content) for c in found] == [
        (None, "Intro line"),
        ("Rules", "Be kind.\n```\n# not a heading\n```"),
    ]


def test_long_sections_are_split_with_overlap_and_never_merged() -> None:
    words = " ".join(f"w{n}" for n in range(MAX_WORDS * 2))

    found = chunks_of("text/plain", f"## Long\n{words}\n## Short\nDone.".encode())

    assert [c.heading for c in found] == ["Long", "Long", "Long", "Short"]
    first, second = found[0].content.split(), found[1].content.split()
    assert len(first) == MAX_WORDS
    assert second[:OVERLAP_WORDS] == first[-OVERLAP_WORDS:]
    assert found[2].content.split()[-1] == f"w{MAX_WORDS * 2 - 1}"


def test_the_hash_covers_heading_and_content() -> None:
    hashes = {
        c.content_hash
        for text in ("## A\nsame", "## B\nsame", "## A\nother")
        for c in chunks_of("text/plain", text.encode())
    }

    assert len(hashes) == 3


def body(text: str) -> tuple[str, int, bool]:
    return (text, 10, False)


def test_pdf_chunks_keep_heading_and_page() -> None:
    data = pdf(
        [
            ("Annual leave", 18, True),
            ("Entitlement", 14, False),
            body("You get 25 days."),
            ("Booking", 10, True),
            body("Ask two weeks ahead."),
        ],
        [body("Your manager answers."), ("Carrying over", 14, False), body("Up to 5 days.")],
    )

    assert summary(chunks_of(PDF, data)) == [
        ("Entitlement", 1, "You get 25 days."),
        ("Booking", 1, "Ask two weeks ahead. Your manager answers."),
        ("Carrying over", 2, "Up to 5 days."),
    ]


def test_a_later_piece_of_a_long_pdf_section_has_its_own_page() -> None:
    line = " ".join(["word"] * 10)
    data = pdf(
        [("Long", 14, False), *[body(line)] * 30],
        [body(line)] * 30,
    )

    found = chunks_of(PDF, data)

    assert [c.page for c in found] == [1, 2]
    assert {c.heading for c in found} == {"Long"}


def test_a_heading_wrapped_over_two_lines_is_one_heading() -> None:
    text = "Ask your manager and the HR team before you book anything."
    data = pdf([("Working from", 14, False), ("another country", 14, False), body(text)])

    assert summary(chunks_of(PDF, data)) == [("Working from another country", 1, text)]


def test_a_pdf_locked_only_against_editing_is_read() -> None:
    data = encrypted(pdf([body("Readable.")]), user_password="")

    assert summary(chunks_of(PDF, data)) == [(None, 1, "Readable.")]


def test_word_headings_and_tables_are_kept_in_order() -> None:
    data = docx(
        ("Title", "Expenses"),
        ("Heading 1", "Limits"),
        ("Normal", "Per night:"),
        ("table", [["City", "Euros"], ["Capital", "180"]]),
        ("Normal", "Including breakfast."),
        ("Heading 2", "Claims"),
        ("Normal", "Within 60 days."),
    )

    found = chunks_of(DOCX, data)

    assert [(c.heading, c.page, c.content) for c in found] == [
        ("Limits", None, "Per night:\nCity | Euros\nCapital | 180\nIncluding breakfast."),
        ("Claims", None, "Within 60 days."),
    ]


def test_characters_the_database_cannot_store_are_removed() -> None:
    found = chunks_of("text/plain", b"a\x01b\x0cc")

    assert found[0].content == "abc"


@pytest.mark.parametrize(
    ("content_type", "content", "code"),
    [
        ("text/plain", b"  \n\n# Only a title\n", "no_text"),
        (PDF, pdf([]), "no_text"),
        (DOCX, docx(("Heading 1", "Nothing under me")), "no_text"),
        (PDF, encrypted(pdf([("x", 10, False)]), user_password="secret"), "encrypted"),
        (PDF, b"%PDF-1.7\nrubbish", "unreadable"),
        (DOCX, b"PK\x03\x04rubbish", "unreadable"),
        (DOCX, with_huge_entry(docx(("Normal", "text")), 101), "too_large"),
        (PDF, pdf(*[[("x", 10, False)]] * 1001), "too_large"),
    ],
    ids=["blank", "scanned", "empty-docx", "password", "bad-pdf", "bad-docx", "bomb", "pages"],
)
def test_files_that_cannot_be_read_say_why(content_type: str, content: bytes, code: str) -> None:
    with pytest.raises(Unreadable) as failure:
        parse(content_type, content)

    assert failure.value.code == code


def test_parsing_in_a_separate_process_gives_the_same_result() -> None:
    data = pdf([("Head", 14, False), body("Text.")])

    assert read_sections(PDF, data) == parse(PDF, data) == [Section("Head", [(1, "Text.")])]
    with pytest.raises(Unreadable, match="no_text"):
        read_sections("text/plain", b" ")


def test_a_parser_that_takes_too_long_is_stopped() -> None:
    with pytest.raises(ParsingFailed, match="Processing took too long"):
        read_sections("text/plain", b"text", timeout_seconds=0.001)


def test_the_parser_process_cannot_use_unlimited_memory() -> None:
    code = "from app.parse_child import limit; limit(); bytearray(2 * 1024**3)"

    result = subprocess.run(
        [sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True
    )

    assert "MemoryError" in result.stderr


def test_the_parser_process_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}
    real = subprocess.run

    def spy(*args: object, **kwargs: object) -> object:
        seen.update(kwargs["env"])  # type: ignore[call-overload]
        return real(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setenv("DB_PASSWORD", "secret")
    monkeypatch.setattr(subprocess, "run", spy)

    read_sections("text/plain", b"text")

    assert seen and "DB_PASSWORD" not in seen


def test_a_bold_line_with_nothing_under_it_is_not_lost() -> None:
    text = "Ask your manager and the HR team before you book anything at all."
    data = pdf(
        [
            ("Leave", 14, False),
            body(text),
            ("Never travel without approval", 10, True),
            ("Sickness", 14, False),
            body(text),
            ("Questions: call 4400", 10, True),
        ]
    )

    found = summary(chunks_of(PDF, data))

    assert found == [
        ("Leave", 1, f"{text} Never travel without approval"),
        ("Sickness", 1, f"{text} Questions: call 4400"),
    ]


def test_text_without_spaces_is_still_split() -> None:
    found = chunks_of("text/plain", ("x" * 20_000).encode())

    assert len(found) > 1
    assert max(len(c.content) for c in found) <= MAX_WORDS * 20
