# The pipeline and its tests in a clean, locked environment. The chat is not served from here:
# it listens on 127.0.0.1 only, on purpose (see "What protects the local app" in the README).
#
#   docker build -t aeroverse .
#   docker run --rm aeroverse test                  # the unit tests
#   docker run --rm -v "$PWD/data:/app/data" -v "$PWD/results:/app/results" aeroverse all
#
# `all` needs the network (BTS files) and no API key: the answers come from the committed cache.
# Any other make target works the same way, for example `experiment DRY_RUN=1`.

FROM python:3.11-slim

# git: runs record the commit, and a frozen question file is checked against its tag.
# make: the same entry points as on a laptop.
RUN apt-get update \
    && apt-get install --no-install-recommends --yes git make ca-certificates \
    && apt-get clean \
    && git config --global --add safe.directory /app

# The version CI uses.
COPY --from=ghcr.io/astral-sh/uv:0.8.23 /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so that a change to the code does not install them again.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project

# The code and the history (see .dockerignore for what is left out).
COPY . .
RUN uv sync --locked

# Keys are never baked in: pass one at run time with `--env-file .env` when a new reply is wanted.
ENTRYPOINT ["make"]
CMD ["all"]
