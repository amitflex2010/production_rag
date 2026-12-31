"""Shows each tenant's use of its quota, and changes a tenant's limits.

Usage: python -m app.quota [name [--questions N|default] [--uploads N|default]]
with DB_USER set to the admin role.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from sqlalchemy import Engine, create_engine

from app.repositories.database import database_url
from app.services.quotas import NotChanged, Standing, change_limits, standings
from app.settings import QuotaSettings

HEADINGS = ("tenant", "questions this month", "uploads today")


def _limit(value: str) -> int | None:
    if value == "default":
        return None
    if not value.isdigit() or int(value) > 1_000_000_000:
        raise argparse.ArgumentTypeError(f"not a number from 0, or 'default': {value!r}")
    return int(value)


def _used(used: int, limit: int, own: bool) -> str:
    return f"{used} of {limit}" + ("" if own else " (default)")


def table(rows: Sequence[Standing]) -> str:
    cells = [HEADINGS] + [
        (
            row.tenant,
            _used(row.questions, row.question_limit, row.own_question_limit),
            _used(row.uploads, row.upload_limit, row.own_upload_limit),
        )
        for row in rows
    ]
    widths = [max(len(line[i]) for line in cells) for i in range(len(HEADINGS))]
    return "\n".join(
        "  ".join(value.ljust(width) for value, width in zip(line, widths, strict=True)).rstrip()
        for line in cells
    )


def run(
    argv: Sequence[str], engine: Engine, defaults: QuotaSettings, say: Callable[[str], None]
) -> None:
    parser = argparse.ArgumentParser(prog="quota")
    parser.add_argument("name", nargs="?", help="the organisation to change")
    parser.add_argument("--questions", type=_limit, default=argparse.SUPPRESS)
    parser.add_argument("--uploads", type=_limit, default=argparse.SUPPRESS)
    arguments = vars(parser.parse_args(argv))
    name = arguments.pop("name")
    if arguments and not name:
        parser.error("name the organisation to change")
    with engine.begin() as connection:
        if arguments:
            try:
                change_limits(connection, name, arguments)
            except NotChanged as error:
                parser.error(str(error))
        say(table(standings(connection, defaults, datetime.now(UTC))))


def main() -> None:
    engine = create_engine(database_url(), hide_parameters=True)
    try:
        run(sys.argv[1:], engine, QuotaSettings(), print)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
