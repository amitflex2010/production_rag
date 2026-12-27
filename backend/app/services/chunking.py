"""Cuts sections into passages. A passage never spans two sections."""

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass

from app.services.parsing import Section

# About 500 tokens. A run of more than 20 characters counts as several words, so text that
# extracts without spaces is still split.
MAX_WORDS = 350
OVERLAP_WORDS = 40


@dataclass(frozen=True)
class Chunk:
    position: int
    heading: str | None
    page: int | None
    content: str
    # Covers heading and content: both will be embedded.
    content_hash: str


def chunk(sections: list[Section]) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in sections:
        text = ""
        starts: list[int] = []  # where each part begins in text
        for _, part in section.parts:
            starts.append(len(text))
            text += part + "\n"
        words = [match.span() for match in re.finditer(r"\S{1,20}", text)]
        first = 0
        while first < len(words):
            last = min(first + MAX_WORDS, len(words))
            begin, end = words[first][0], words[last - 1][1]
            content = text[begin:end]
            digest = hashlib.sha256(f"{section.heading or ''}\n{content}".encode()).hexdigest()
            page = section.parts[bisect_right(starts, begin) - 1][0]
            chunks.append(Chunk(len(chunks), section.heading, page, content, digest))
            if last == len(words):
                break
            first = last - OVERLAP_WORDS
    return chunks
