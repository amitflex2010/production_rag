from fastapi import APIRouter

from app.api.auth import CurrentPrincipal
from app.services.auth import Principal

router = APIRouter()


@router.get("/me")
def me(principal: CurrentPrincipal) -> Principal:
    return principal
