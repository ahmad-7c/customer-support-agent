# Production image for the support agent API.
#   docker compose up -d --build app        (reads secrets from .env at run time, never at build)
#
# Stage 1 builds the virtualenv with uv from the locked dependencies; stage 2 copies only that
# venv and the files the app needs, and runs as an unprivileged user. No .env is ever copied in
# (see .dockerignore): secrets are passed as environment variables when the container starts.

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first, so code changes do not reinstall them (layer cache).
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim AS runtime
RUN groupadd --system app && useradd --system --gid app --no-create-home --home-dir /app app
WORKDIR /app
# Code stays owned by root: the app user can run it but not change it.
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY knowledge ./knowledge
COPY eval ./eval
COPY scripts ./scripts
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]
# --no-proxy-headers: X-Forwarded-For is ignored, so a client cannot fake its IP to dodge the
# rate limits. Behind your own reverse proxy, replace it with --proxy-headers and
# --forwarded-allow-ips=<proxy ip> (see docs/real-testing.md).
CMD ["uvicorn", "support_agent.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
