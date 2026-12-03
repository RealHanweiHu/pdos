# PDOS Next backend image for API, Temporal Worker, migrations, and ops probe (D210).
FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG UV_DEFAULT_INDEX=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_DEFAULT_INDEX=$UV_DEFAULT_INDEX \
    PIP_INDEX_URL=$PIP_INDEX_URL \
    PATH="/opt/venv/bin:$PATH"

RUN pip install --no-cache-dir -i "$PIP_INDEX_URL" uv

WORKDIR /app
COPY packages/pdos-agent-runtime /app/packages/pdos-agent-runtime
COPY server/pyproject.toml server/uv.lock /app/server/

WORKDIR /app/server
RUN if [ "$UV_DEFAULT_INDEX" = "https://pypi.org/simple" ]; then \
      uv sync --frozen --no-dev; \
    else \
      uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/req.txt && \
      uv venv /opt/venv && \
      uv pip install --python /opt/venv/bin/python --index-url "$UV_DEFAULT_INDEX" -r /tmp/req.txt && \
      rm -f /tmp/req.txt; \
    fi

COPY server /app/server
COPY assets/cehub /app/assets/cehub
COPY docs/design/category-seeds /app/docs/design/category-seeds

RUN useradd --system --uid 10001 --create-home pdos && \
    mkdir -p /var/lib/pdos/objects /var/lib/pdos/research /var/lib/pdos/mcp /var/lib/pdos/probe && \
    chmod 0700 /var/lib/pdos/objects /var/lib/pdos/research /var/lib/pdos/mcp /var/lib/pdos/probe && \
    chown -R pdos:pdos /var/lib/pdos /app

USER pdos
WORKDIR /app/server
