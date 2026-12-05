# ProjAeroVerse

**Project AeroVerse: does a semantic layer beat a better prompt for text-to-SQL on messy US flight data?**

An end-to-end Python system over US Bureau of Transportation Statistics (BTS) on-time flight data,
plus a controlled experiment: the same model, questions and database in every run, with only the
context given to the model changing. Course project for CS 5130, Northeastern University.

**Status:** project setup only. The pipeline steps are placeholders that print "not implemented yet",
and there are no results. See [docs/PROGRESS.md](docs/PROGRESS.md).

## Setup

Requires [uv](https://docs.astral.sh/uv/) and make. uv provides Python 3.11 and a project-local
virtual environment.

```sh
uv sync                    # create .venv from uv.lock
cp .env.example .env       # then add your GEMINI_API_KEY (never committed)
uv run pre-commit install  # optional: lint on every commit
```

## Usage

```sh
make lint                                  # ruff lint and format check
make test                                  # pytest with coverage (no network, no API calls)
make all CONFIG=configs/final.yaml         # data, ingest, marts, layers, experiment, report
make experiment CONFIG=configs/smoke.yaml  # small run on development questions
uv run aeroverse --help                    # the same steps as CLI commands
```

## Layout

| Path | Contents |
| --- | --- |
| `src/aeroverse/` | The Python package |
| `layers/` | Semantic layers (curated, drafted, reviewed) and the review log |
| `questions/` | Development and test questions |
| `contracts/` | Data-quality contracts |
| `configs/` | One YAML file per run |
| `results/` | Run results and figures |
| `docs/` | [Architecture](docs/architecture.md) and [progress](docs/PROGRESS.md) |
| `tests/` | Unit tests |

## Licence

[MIT](LICENSE)
