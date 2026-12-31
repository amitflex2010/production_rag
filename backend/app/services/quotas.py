"""How much of its quota a tenant has used: questions a calendar month, uploads a day, in UTC.

The count is read before the work and recorded after it, so requests already under way can take a
tenant slightly past its limit.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Connection, Engine

from app.repositories import quotas as repository
from app.repositories.setup import find_tenants
from app.repositories.tenant import tenant_transaction
from app.services.documents import TenantNotSetUp
from app.settings import QuotaSettings


class QuotaExceeded(Exception):
    def __init__(self, resets_at: datetime) -> None:
        super().__init__("Over quota")
        self.resets_at = resets_at


def month_start(now: datetime) -> datetime:
    return day_start(now).replace(day=1)


def day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def next_month(now: datetime) -> datetime:
    # 32 days from the first is always in the following month.
    return month_start(month_start(now) + timedelta(days=32))


def next_day(now: datetime) -> datetime:
    return day_start(now) + timedelta(days=1)


class Quotas:
    def __init__(self, engine: Engine, defaults: QuotaSettings) -> None:
        self._engine = engine
        self._defaults = defaults

    def check_questions(self, tenant_id: UUID, now: datetime) -> None:
        with tenant_transaction(self._engine, tenant_id) as connection:
            limit = self._own(connection, tenant_id, "monthly_question_limit")
            if limit is None:
                limit = self._defaults.questions_per_month
            if repository.questions_since(connection, month_start(now)) >= limit:
                raise QuotaExceeded(next_month(now))

    def check_uploads(self, tenant_id: UUID, now: datetime) -> None:
        with tenant_transaction(self._engine, tenant_id) as connection:
            limit = self._own(connection, tenant_id, "daily_upload_limit")
            if limit is None:
                limit = self._defaults.uploads_per_day
            if repository.uploads_since(connection, day_start(now)) >= limit:
                raise QuotaExceeded(next_day(now))

    def _own(self, connection: Connection, tenant_id: UUID, column: str) -> int | None:
        row = repository.limits(connection, tenant_id)
        # Without the row nothing could be counted for it, so it would never reach a limit.
        if row is None:
            raise TenantNotSetUp
        value: int | None = row[column]
        return value


@dataclass(frozen=True)
class Standing:
    tenant: str
    questions: int
    question_limit: int
    own_question_limit: bool
    uploads: int
    upload_limit: int
    own_upload_limit: bool


def standings(connection: Connection, defaults: QuotaSettings, now: datetime) -> list[Standing]:
    result = []
    for row in repository.overview(connection, month_start(now), day_start(now)):
        questions = row["monthly_question_limit"]
        uploads = row["daily_upload_limit"]
        result.append(
            Standing(
                row["name"],
                row["questions"],
                defaults.questions_per_month if questions is None else questions,
                questions is not None,
                row["uploads"],
                defaults.uploads_per_day if uploads is None else uploads,
                uploads is not None,
            )
        )
    return result


class NotChanged(Exception):
    pass


def change_limits(connection: Connection, name: str, changes: dict[str, int | None]) -> None:
    found = find_tenants(connection, name)
    if not found:
        raise NotChanged(f"No organisation is called {name!r}.")
    if len(found) > 1:
        raise NotChanged(f"More than one organisation is called {name!r}.")
    repository.set_limits(connection, found[0][0], changes)
