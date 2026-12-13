# The chat online: the pipeline, the built pages and the web server, behind the proxy of
# deploy/compose.yaml. Build from the repository root (see docs/deploy.md):
#
#   docker compose -f deploy/compose.yaml build
#
# Keys and data are never baked in: the key comes from .env at run time, and the database is
# built on the server (or copied there) into the mounted data folder.

# The pages, with the Node.js version CI uses. They are the same files on every CPU, so they are
# built on the builder's own platform, also when the image is for another one.
FROM --platform=$BUILDPLATFORM node:22-slim AS pages
WORKDIR /pages
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim

# git: the pipeline records the commit; make: the same entry points as on a laptop.
RUN apt-get update \
    && apt-get install --no-install-recommends --yes git make ca-certificates \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && git config --global --add safe.directory /app

COPY --from=ghcr.io/astral-sh/uv:0.8.23 /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

COPY . .
RUN uv sync --locked --no-dev
COPY --from=pages /pages/dist frontend/dist

# An ordinary user, and the installed command itself: nothing is installed or compiled at start, so
# the container can run with a read-only file system (deploy/compose.yaml).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin aeroverse
USER 10001
# No home folder: the few files libraries keep go to the temporary folder.
ENV HOME=/tmp MPLCONFIGDIR=/tmp/matplotlib
EXPOSE 8765
ENTRYPOINT ["/app/.venv/bin/aeroverse"]
CMD ["web", "--config", "configs/public.yaml"]
