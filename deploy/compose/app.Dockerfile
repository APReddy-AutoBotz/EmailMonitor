# EmailMonitor application image for the Compose deployment (WP-1.1; web build WP-1.5e).
# Same pinned base and locked dependencies as scripts/packaging/ServiceRuntime.Dockerfile.

# Operator web app, built once at image build time (Node 24.22.3, digest-pinned;
# pnpm version as in CI). Only the static output reaches the runtime image.
FROM --platform=linux/amd64 node@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS web
WORKDIR /web/apps/web
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN npm install --global pnpm@11.25.0 && pnpm install --frozen-lockfile
COPY apps/web ./
RUN pnpm build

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
# Served by the production API (runtime/production_api.py: /opt/emailmonitor/static-web).
COPY --from=web /web/apps/web/dist ./static-web
ENV PATH="/opt/emailmonitor/services/backend/.venv/bin:$PATH" \
    PYTHONPATH="/opt/emailmonitor/services/backend/src" \
    PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
# Idle until a command is run in it (docker compose exec / run). The production
# profile (compose.production.yaml) sets each service's entrypoint and command.
CMD ["python", "-c", "import signal; signal.pause()"]
