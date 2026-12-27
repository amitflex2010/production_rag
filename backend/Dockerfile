FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13.18-slim-trixie AS base
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# uv stays out of the runtime image.
FROM base AS tools
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./

FROM tools AS test
RUN uv sync --locked
COPY . .
RUN useradd --system --create-home tester && chown -R tester /srv
USER tester
CMD ["pytest", "-p", "no:cacheprovider"]

FROM tools AS deps
RUN uv sync --locked --no-dev

FROM base AS runtime
# pip is not needed at run time, and its bundled libraries carry known vulnerabilities.
RUN python -m pip uninstall -y pip
COPY --from=deps /opt/venv /opt/venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
RUN useradd --system --no-create-home appuser
# A new volume mounted here takes this owner, so the API can write to it.
RUN mkdir -p /data/documents && chown appuser /data/documents
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
