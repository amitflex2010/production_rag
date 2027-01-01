import logging

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api import documents, escalation, feedback, health, me, questions, unanswered
from app.api.body_limit import BodyLimit
from app.settings import settings

logger = logging.getLogger(__name__)

# No documentation pages: they list every route to anyone who asks.
app = FastAPI(title=settings.name, openapi_url=None, docs_url=None, redoc_url=None)


@app.exception_handler(SQLAlchemyError)
def database_failed(request: Request, error: SQLAlchemyError) -> JSONResponse:
    # Left to itself the error is logged whole, and its message can quote what was sent.
    logger.warning("A database query failed (%s)", type(error).__name__)
    return JSONResponse(
        {"detail": "The service is temporarily unavailable"},
        status.HTTP_503_SERVICE_UNAVAILABLE,
    )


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
