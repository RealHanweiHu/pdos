# PDOS Next backend image for API, Temporal Worker, migrations, and ops probe (D210).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

RUN pip install --no-cache-dir uv

WORKDIR /app
COPY packages/pdos-agent-runtime /app/packages/pdos-agent-runtime
COPY server/pyproject.toml server/uv.lock /app/server/

WORKDIR /app/server
RUN uv sync --frozen --no-dev

COPY server /app/server
COPY assets/cehub /app/assets/cehub

RUN useradd --system --uid 10001 --create-home pdos && \
    mkdir -p /var/lib/pdos/objects /var/lib/pdos/research /var/lib/pdos/mcp /var/lib/pdos/probe && \
    chown -R pdos:pdos /var/lib/pdos /app

USER pdos
WORKDIR /app/server
