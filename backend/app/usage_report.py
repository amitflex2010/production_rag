"""Shows latency, tokens and estimated cost for each tenant and day.

Usage: python -m app.usage_report [days, default 30], with DB_USER set to the admin role.
"""

import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text

from app.repositories.database import database_url
from app.services.usage import Day, report
from app.settings import UsageSettings

HEADINGS = (
    "day", "tenant", "questions", "failed", "median ms", "95% ms", "slowest ms",
    "tokens in", "tokens out", "failed calls", "cost",
)  # fmt: skip


def table(rows: Sequence[Day]) -> str:
    cells = [HEADINGS] + [
        tuple(
            "-" if value is None else str(value)
            for value in (
                row.day,
                row.tenant,
                row.questions,
                row.failed,
                row.median_ms,
                row.p95_ms,
                row.slowest_ms,
                row.tokens_in,
                row.tokens_out,
                row.failed_calls,
                "no price" if row.cost is None else f"${row.cost:.4f}",
            )
        )  # fmt: skip
        for row in rows
    ]
    widths = [max(len(line[i]) for line in cells) for i in range(len(HEADINGS))]
    return "\n".join(
        "  ".join(value.ljust(width) for value, width in zip(line, widths, strict=True)).rstrip()
        for line in cells
    )


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    since = datetime.now(UTC).date() - timedelta(days=days - 1)
    settings = UsageSettings()
    engine = create_engine(database_url(), hide_parameters=True)
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        rows = report(connection, since, settings.prices)
    engine.dispose()
    if not rows:
        print(f"Nothing recorded since {since}.")
        return
    print(table(rows))
    print(f"\nDays are UTC. Cost is an estimate from prices checked on {settings.prices_date}.")


if __name__ == "__main__":
    main()
