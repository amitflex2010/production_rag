from fastapi import FastAPI

from app.api import health, me
from app.settings import settings

app = FastAPI(title=settings.name)
app.include_router(health.router)
app.include_router(me.router)
