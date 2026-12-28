"""Vectors of the sample texts, kept in the repository so that tests need no OpenAI key.

One line of JSON (model and text hashes), then the vectors as 16-bit floats.
"""

import hashlib
import json
import struct
from pathlib import Path

from app.repositories.embedder import DIMENSIONS

_ONE = struct.Struct(f"<{DIMENSIONS}e")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def save(path: Path, model: str, vectors: dict[str, list[float]]) -> None:
    hashes = sorted(vectors)
    header = json.dumps({"model": model, "hashes": hashes}).encode()
    body = b"".join(_ONE.pack(*vectors[h]) for h in hashes)
    path.write_bytes(header + b"\n" + body)


def load(path: Path) -> tuple[str, dict[str, list[float]]]:
    header, _, body = path.read_bytes().partition(b"\n")
    data = json.loads(header)
    rows = (list(values) for values in _ONE.iter_unpack(body))
    return data["model"], dict(zip(data["hashes"], rows, strict=True))
