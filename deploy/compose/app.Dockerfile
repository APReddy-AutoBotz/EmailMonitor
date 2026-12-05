# EmailMonitor application image for the Compose deployment (WP-1.1).
# Same pinned base and locked dependencies as scripts/packaging/ServiceRuntime.Dockerfile.
FROM --platform=linux/amd64 python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2 AS dependencies
WORKDIR /opt/emailmonitor/services/backend
COPY services/backend/pyproject.toml services/backend/uv.lock ./
RUN python -m pip install --no-cache-dir uv==0.12.23 && uv sync --locked --no-dev

FROM --platform=linux/amd64 python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
WORKDIR /opt/emailmonitor
COPY --from=dependencies /opt/emailmonitor/services/backend/.venv ./services/backend/.venv
COPY services/backend/src ./services/backend/src
COPY services/backend/migrations ./services/backend/migrations
COPY services/backend/alembic.ini ./services/backend/alembic.ini
COPY fixtures ./fixtures
COPY contracts ./contracts
ENV PATH="/opt/emailmonitor/services/backend/.venv/bin:$PATH" \
    PYTHONPATH="/opt/emailmonitor/services/backend/src" \
    PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
# Idle until a command is run in it (docker compose exec / run). The durable
# API/worker processes need the production runtime composition (not yet built).
CMD ["python", "-c", "import signal; signal.pause()"]
