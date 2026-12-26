from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class Health(BaseModel):
    status: str


@router.get("/health")
def health() -> Health:
    """Liveness only: the API process is up. Dependencies have their own healthchecks."""
    return Health(status="ok")
