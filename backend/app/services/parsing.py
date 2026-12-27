"""Turns a file into sections: a heading and its text, with page numbers for PDFs.

Runs in the separate parser process (see sandbox.py). The text is data only.
"""

import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field

from docx import Document
from docx.table import Table
from pypdf import PageObject, PdfReader

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_PAGES = 1000
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_CHARACTERS = 5_000_000
# PostgreSQL text cannot hold NUL or lone surrogates; other control characters are noise.
_UNSTORABLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")
_MARKDOWN_HEADING = re.compile(r"#{1,6}[ \t]+(.+)")


class Unreadable(Exception):
    """The file will never parse. code is one of no_text, encrypted, unreadable, too_large."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Section:
    heading: str | None
    # (page or None, text), in order.
    parts: list[tuple[int | None, str]] = field(default_factory=list)


class _Builder:
    def __init__(self) -> None:
        self._sections = [Section(None)]

    def heading(self, text: str) -> None:
        self._sections.append(Section(_clean(text).strip()))

    def line(self, text: str, page: int | None = None) -> None:
        self._sections[-1].parts.append((page, _clean(text)))

    def sections(self) -> list[Section]:
        """Without empty ones: a heading with nothing under it is not a passage."""
        kept = [s for s in self._sections if any(text.strip() for _, text in s.parts)]
        if not kept:
            raise Unreadable("no_text")
        if sum(len(text) for s in kept for _, text in s.parts) > MAX_CHARACTERS:
            raise Unreadable("too_large")
        return kept


def _clean(text: str) -> str:
    return _UNSTORABLE.sub("", text.replace("\r\n", "\n"))


def _parse_text(content: bytes, builder: _Builder) -> None:
    fenced = False
    for line in content.decode("utf-8-sig").replace("\r\n", "\n").split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        heading = None if fenced else _MARKDOWN_HEADING.fullmatch(line)
        if heading:
            builder.heading(heading.group(1))
        else:
            builder.line(line)


def _parse_docx(content: bytes, builder: _Builder) -> None:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise Unreadable("too_large")
    for block in Document(io.BytesIO(content)).iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                # A merged cell is returned once per column it covers.
                cells = dict.fromkeys(cell._tc for cell in row.cells)
                texts = {cell._tc: cell.text for cell in row.cells}
                builder.line(" | ".join(texts[cell] for cell in cells))
            continue
        style = (block.style.name if block.style else None) or ""
        if style.startswith(("Heading", "Title")) and block.text.strip():
            builder.heading(block.text)
        else:
            builder.line(block.text)


@dataclass
class _Line:
    page: int
    text: str
    size: float
    bold: bool


def _page_lines(page: PageObject, number: int) -> list[_Line]:
    # (text, size, bold) fragments of the line being read.
    fragments: list[tuple[str, float, bool]] = []
    lines: list[_Line] = []

    def end_line() -> None:
        text = "".join(f[0] for f in fragments).strip()
        visible = [f for f in fragments if f[0].strip()]
        if text:
            size = max(f[1] for f in visible)
            lines.append(_Line(number, text, size, all(f[2] for f in visible)))
        fragments.clear()

    def visit(text: str, cm: list[float], tm: list[float], font: object, size: float) -> None:
        # Some producers use a 1 point font and scale it through the matrices.
        scale = (tm[2] ** 2 + tm[3] ** 2) ** 0.5 * (cm[2] ** 2 + cm[3] ** 2) ** 0.5
        name = str(font.get("/BaseFont", "")) if isinstance(font, dict) else ""
        for index, piece in enumerate(text.split("\n")):
            if index:
                end_line()
            fragments.append((piece, round(size * scale, 1), "bold" in name.lower()))

    page.extract_text(visitor_text=visit)
    end_line()
    return lines


def _parse_pdf(content: bytes, builder: _Builder) -> None:
    reader = PdfReader(io.BytesIO(content))
    # Many PDFs are encrypted only to restrict editing, and open with an empty password.
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("encrypted")
    if len(reader.pages) > MAX_PAGES:
        raise Unreadable("too_large")
    lines = [
        line for number, page in enumerate(reader.pages, 1) for line in _page_lines(page, number)
    ]
    if not lines:
        return
    sizes: Counter[float] = Counter()
    for line in lines:
        sizes[line.size] += len(line.text)
    body = sizes.most_common(1)[0][0]

    def is_bigger(line: _Line) -> bool:
        return line.size >= body * 1.15

    def is_heading(line: _Line) -> bool:
        # A best guess: PDFs do not mark headings.
        if len(line.text) > 150:
            return False
        bold = line.bold and line.size >= body and not line.text.endswith(".")
        return is_bigger(line) or bold

    heading: list[_Line] = []

    def end_heading(has_text: bool) -> None:
        if not heading:
            return
        if has_text or is_bigger(heading[0]):
            builder.heading(" ".join(part.text for part in heading))
        else:
            # Only bold, with nothing under it: more likely a sentence than a heading.
            for part in heading:
                builder.line(part.text, part.page)
        heading.clear()

    for line in lines:
        if is_heading(line):
            if heading and (heading[-1].size, heading[-1].page) != (line.size, line.page):
                end_heading(has_text=False)
            heading.append(line)
            continue
        end_heading(has_text=True)
        builder.line(line.text, line.page)
    end_heading(has_text=False)


_PARSERS = {
    "application/pdf": _parse_pdf,
    DOCX: _parse_docx,
    "text/plain": _parse_text,
    "text/markdown": _parse_text,
}


def parse(content_type: str, content: bytes) -> list[Section]:
    builder = _Builder()
    try:
        _PARSERS[content_type](content, builder)
    except (Unreadable, MemoryError):
        raise
    except Exception:  # parser libraries raise many kinds of error on damaged files
        raise Unreadable("unreadable") from None
    return builder.sections()
