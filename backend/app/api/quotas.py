"""Refuses a tenant that has used up its quota, before anything is spent or read."""

import math
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal
from app.repositories.database import get_engine
from app.services.documents import TenantNotSetUp
from app.services.quotas import QuotaExceeded, Quotas
from app.settings import QuotaSettings


@lru_cache
def get_quota_settings() -> QuotaSettings:
    return QuotaSettings()


def get_quotas(
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[QuotaSettings, Depends(get_quota_settings)],
) -> Quotas:
    return Quotas(engine, settings)


def _refuse(
    check: Callable[[datetime], None], code: str, message: Callable[[datetime], str]
) -> None:
    now = datetime.now(UTC)
    try:
        check(now)
    except TenantNotSetUp:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tenant is not set up") from None
    except QuotaExceeded as error:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"code": code, "message": message(error.resets_at)},
            {"Retry-After": str(math.ceil((error.resets_at - now).total_seconds()))},
        ) from None


def within_question_quota(
    principal: CurrentPrincipal, quotas: Annotated[Quotas, Depends(get_quotas)]
) -> None:
    _refuse(
        lambda now: quotas.check_questions(principal.tenant_id, now),
        "question_quota",
        lambda resets: (
            "Your organisation has reached its question limit for this month. "
            f"It resets on {resets.day} {resets:%B}."
        ),
    )


def within_upload_quota(
    principal: CurrentPrincipal, quotas: Annotated[Quotas, Depends(get_quotas)]
) -> None:
    _refuse(
        lambda now: quotas.check_uploads(principal.tenant_id, now),
        "upload_quota",
        lambda _: (
            "Your organisation has reached its upload limit for today. It resets at 00:00 UTC."
        ),
    )
