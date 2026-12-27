"""Reads the sample data for tests. Ingestion (story 2.3) has its own parser."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


@dataclass(frozen=True)
class SampleDocument:
    path: str  # "tenant-a/hr/annual-leave.txt"
    tenant: str
    department: str
    title: str
    sections: dict[str, str]


def load(name: str) -> Any:
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


def documents() -> dict[str, SampleDocument]:
    found = {}
    for file in sorted(SAMPLES.glob("*/*/*.txt")):
        path = file.relative_to(SAMPLES).as_posix()
        tenant, department, _ = path.split("/")
        title, *parts = file.read_text(encoding="utf-8").split("\n## ")
        assert title.startswith("# "), path
        sections = {}
        for part in parts:
            heading, _, body = part.partition("\n")
            assert heading not in sections, f"{path}: repeated section {heading}"
            sections[heading] = " ".join(body.split())
        found[path] = SampleDocument(path, tenant, department.upper(), title[2:].strip(), sections)
    return found
