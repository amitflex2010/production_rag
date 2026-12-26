FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13.18-slim-trixie AS base
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./

FROM base AS test
RUN uv sync --locked
COPY . .
CMD ["pytest", "-p", "no:cacheprovider"]

FROM base AS runtime
RUN uv sync --locked --no-dev
COPY app ./app
RUN useradd --system --no-create-home appuser
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
