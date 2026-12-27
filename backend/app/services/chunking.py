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
# Bytes, so that heading and content stay under the embedding model's 8,192 tokens in any script.
MAX_BYTES = 6500
MAX_HEADING = 200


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
        heading = section.heading[:MAX_HEADING] if section.heading else section.heading
        first = 0
        while first < len(words):
            last = min(first + MAX_WORDS, len(words))
            begin = words[first][0]
            while last > first + 1 and len(text[begin : words[last - 1][1]].encode()) > MAX_BYTES:
                last -= 1
            end = words[last - 1][1]
            content = text[begin:end]
            digest = hashlib.sha256(f"{heading or ''}\n{content}".encode()).hexdigest()
            page = section.parts[bisect_right(starts, begin) - 1][0]
            chunks.append(Chunk(len(chunks), heading, page, content, digest))
            if last == len(words):
                break
            # At least half a chunk further on, or long gaps would repeat nearly every word.
            first = max(last - OVERLAP_WORDS, first + (last - first + 1) // 2)
    return chunks
