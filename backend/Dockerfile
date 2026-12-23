FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.11.18-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf AS base

FROM base AS builder

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

# Copy project metadata and lock file first (better caching)
COPY pyproject.toml uv.lock ./

# Install dependencies (no dev) into project venv (.venv)
RUN uv sync --frozen --no-dev --no-cache

FROM base

# curl is used by HEALTHCHECK and deploy/blue-green.sh
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# UID 1000 owns the existing production volumes. Only storage is writable by the app.
RUN adduser --disabled-password --gecos '' --uid 1000 appuser && \
    install -d -o appuser -g appuser .exercise_images .chat_attachments .workout_photos

COPY --from=builder /app/.venv ./.venv

# Copy application code
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
COPY main.py ./
COPY --chmod=0755 run.sh ./

USER appuser

# Expose port
EXPOSE 8000

# start-period covers the migrations run.sh applies before Uvicorn starts
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -fsS http://localhost:8000/health/ready || exit 1

# Command to run the application
CMD ["/app/run.sh"]
