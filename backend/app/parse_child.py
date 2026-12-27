"""The parser process: file on stdin, sections as JSON on stdout.

It gets no settings or secrets, and limits its own memory and CPU time before reading the file.
"""

import json
import resource
import sys
from dataclasses import asdict

MEMORY_BYTES = 1024 * 1024 * 1024
CPU_SECONDS = 60


def limit() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))


def main() -> None:
    limit()
    from app.services.parsing import Unreadable, parse

    try:
        sections = parse(sys.argv[1], sys.stdin.buffer.read())
        result: dict[str, object] = {"sections": [asdict(section) for section in sections]}
    except Unreadable as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "too_large"}
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
