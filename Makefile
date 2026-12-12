# Compatible with GNU Make 3.81 (the macOS system make).
# Recipes use relative paths only: the repository path may contain spaces.

CONFIG ?= configs/final.yaml
LIMIT ?=
DRY_RUN ?=

RUN := uv run --locked
AEROVERSE := $(RUN) aeroverse
LIMIT_FLAG = $(if $(LIMIT),--limit $(LIMIT))

.DEFAULT_GOAL := all
.PHONY: all data ingest marts layers experiment report writeup latency frontend frontend-test web share share-stop harness-check crosscheck defects ablation pack-cache test lint secrets audit

# Recursive calls keep the steps in order even under make -j.
all:
	$(MAKE) data
	$(MAKE) ingest
	$(MAKE) marts
	$(MAKE) layers
	$(MAKE) experiment
	$(MAKE) report

data ingest marts layers crosscheck defects pack-cache:
	$(AEROVERSE) $@ --config "$(CONFIG)"

experiment:
	$(AEROVERSE) $@ --config "$(CONFIG)" $(LIMIT_FLAG) $(if $(DRY_RUN),--dry-run)

# Costs money, so it is not part of `all`: `make ablation DRY_RUN=1` estimates it first.
ablation:
	$(AEROVERSE) ablate --config "$(CONFIG)" $(LIMIT_FLAG) $(if $(DRY_RUN),--dry-run)

report latency writeup:
	$(AEROVERSE) $@ --config "$(CONFIG)" $(LIMIT_FLAG)

# The web interface. Needs Node.js to build the pages; not part of `all`.
frontend:
	cd frontend && npm ci --no-fund --no-audit && npm run build

# Tests of the web pages. Needs Node.js; not part of `all`.
frontend-test:
	cd frontend && npm ci --no-fund --no-audit && npm test

web: frontend
	$(AEROVERSE) web --config "$(CONFIG)" $(if $(NEW_SESSION),--new-session)

# Share the chat from this machine over HTTPS at no cost (docs/deploy.md). Needs Docker and
# cloudflared; works while this machine is on. Not part of `all`.
share:
	sh deploy/share.sh

share-stop:
	sh deploy/share.sh stop

# Always the starter questions, whatever CONFIG says.
harness-check:
	$(AEROVERSE) harness-check --config configs/starter.yaml $(LIMIT_FLAG)

test:
	$(RUN) pytest

# Look for API keys in the tracked files and in every commit.
secrets:
	$(AEROVERSE) secrets --history

# Check the locked dependencies against published vulnerabilities. Needs the network.
PIP_AUDIT := pip-audit@2.10.1
AUDITED := .venv/audited-requirements.txt
audit:
	uv export --locked --all-groups --no-emit-project --quiet --output-file $(AUDITED)
	uvx $(PIP_AUDIT) --require-hashes --disable-pip --requirement $(AUDITED)
	cd frontend && npm audit

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .
