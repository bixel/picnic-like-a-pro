# ---------------------------------------------------------------------------
# Stage 1: resolve production dependencies
# ---------------------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder
WORKDIR /app
COPY pyproject.toml uv.lock ./
# --frozen with no fallback: a missing or stale lock must fail the build rather
# than silently resolving fresh from PyPI. Run `uv lock` after editing deps.
RUN uv sync --frozen --no-dev --no-install-project

# ---------------------------------------------------------------------------
# Stage 1b: build the reporting UI (frontend/dist), served by `uv run web`
# ---------------------------------------------------------------------------
FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2: test image (dev dependencies + test suite)
#
# Built explicitly with `--target test`; a plain `docker build` must keep
# yielding the production runtime stage below, so this stage stays in front.
#   docker build --target test -t picnic-test .
# ---------------------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS test
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --group dev --no-install-project
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY tests/ ./tests/
# tests/test_migrations.py runs `alembic upgrade head` against a temp database.
COPY alembic.ini ./
COPY alembic/ ./alembic/
# tests/test_web.py compares the committed API schema with the FastAPI app.
COPY frontend/openapi.json ./frontend/openapi.json

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src:/app" \
    PICNIC_MOCK=true
RUN mkdir -p /app/data

ENTRYPOINT []
CMD ["pytest", "--cov=picnic_meal_planner", "--cov-report=term-missing", "--cov-report=html", "-v"]

# ---------------------------------------------------------------------------
# Stage 3: production runtime (default build target — must remain last)
# ---------------------------------------------------------------------------
FROM python:3.13-slim-bookworm AS runtime
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY --from=builder /app/.venv /app/.venv
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY pyproject.toml ./
# Required so `alembic upgrade head` — the documented production deploy step —
# can be run inside the container.
COPY alembic.ini ./
COPY alembic/ ./alembic/
# The reporting UI; the same image runs it with `command: ["web"]`
# (WEB_STATIC_DIR defaults to frontend/dist, relative to /app).
COPY --from=frontend /frontend/dist ./frontend/dist

ENV PATH="/app/.venv/bin:$PATH"
RUN mkdir -p /app/data

ENTRYPOINT ["uv", "run"]
CMD ["bot"]
