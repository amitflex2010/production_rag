from fastapi import FastAPI

from app.api import documents, escalation, feedback, health, me, questions, unanswered
from app.api.body_limit import BodyLimit
from app.settings import settings

app = FastAPI(title=settings.name)
app.add_middleware(BodyLimit)
app.include_router(health.router)
app.include_router(me.router)
app.include_router(questions.router)
app.include_router(documents.router)
app.include_router(documents.admin_router)
app.include_router(documents.departments_router)
app.include_router(unanswered.admin_router)
app.include_router(feedback.router)
app.include_router(escalation.router)
app.include_router(feedback.admin_router)
