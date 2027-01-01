# syntax=docker/dockerfile:1

FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN uv sync --frozen --no-dev

COPY alembic.ini ./
COPY bin/ bin/
COPY migrations/ migrations/
COPY --from=frontend /build/dist frontend/dist

RUN useradd --system --uid 1000 --home-dir /app lighthouse \
    && mkdir -p /app/data && chown lighthouse /app/data
USER lighthouse

ARG APP_VERSION=""
ENV APP_VERSION=$APP_VERSION
ENV PATH="/app/.venv/bin:$PATH" \
    LIGHTHOUSE_ALEMBIC_INI=/app/alembic.ini \
    LIGHTHOUSE_FRONTEND_DIST=/app/frontend/dist
VOLUME /app/data
EXPOSE 8000
CMD ["python", "-m", "lighthouse.worker"]
