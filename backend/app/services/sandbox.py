"""Runs the parser in its own process, so a hostile file cannot stall or exhaust the worker."""

import json
import os
import subprocess
import sys
from pathlib import Path

from app.services.parsing import Section, Unreadable

TIMEOUT_SECONDS = 60
_ROOT = Path(__file__).resolve().parents[2]


class ParsingFailed(Exception):
    """May work on another attempt. The message is safe to show."""


def read_sections(
    content_type: str, content: bytes, timeout_seconds: float = TIMEOUT_SECONDS
) -> list[Section]:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.parse_child", content_type],
            input=content,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # could quote document text
            timeout=timeout_seconds,
            cwd=_ROOT,
            # Nothing from our environment: it holds the database password.
            env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
            check=True,
        )
        data = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ParsingFailed("Processing took too long") from None
    except (subprocess.CalledProcessError, ValueError):
        raise ParsingFailed("Processing failed") from None
    if "error" in data:
        raise Unreadable(data["error"])
    return [
        Section(s["heading"], [(page, text) for page, text in s["parts"]]) for s in data["sections"]
    ]
