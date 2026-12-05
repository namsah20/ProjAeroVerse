# ProjAeroVerse

**Project AeroVerse: does a semantic layer beat a better prompt for text-to-SQL on messy US flight data?**

An end-to-end Python system over US Bureau of Transportation Statistics (BTS) on-time flight data,
plus a controlled experiment: the same model, questions and database in every run, with only the
context given to the model changing. Course project for CS 5130, Northeastern University.

**Status:** every pipeline step works end to end. The run on the test questions has not happened
yet, so there are no final results. The numbers in `results/dev/` come from the 20 development
questions used for tuning and say nothing about test performance. See
[docs/PROGRESS.md](docs/PROGRESS.md).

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
uv run aeroverse --help                    # the same steps as CLI commands
```

## The experiment

Seven context setups, 75 test questions, 3 repeats and 2 Gemini models (3,150 calls). The model,
questions, database, output format and one retry on failing SQL are the same everywhere.

| Setup | Context given to the model |
| --- | --- |
| A | Bare schema |
| B | Schema with column notes |
| C | Slice of the curated semantic layer, picked by a deterministic retriever |
| D-raw | Slice of a layer drafted by the model from schema, notes and a data profile |
| D-reviewed | The drafted layer after the logged fixes in `layers/review_log.csv` |
| E | Engineered prompt with few-shot examples from the development set, no layer |
| F | The curated layer's definitions as plain prose |

Hypotheses are in [CLAUDE.md](CLAUDE.md), the way they are tested in
[docs/analysis_plan.md](docs/analysis_plan.md), and the ground-truth definitions in
[docs/business_rules.md](docs/business_rules.md).

## Running it

| Step | Does | Needs an API key |
| --- | --- | --- |
| `data` | Download raw BTS files and verify checksums | no |
| `ingest` | Parquet and data-quality contracts | no |
| `marts` | Star schema in DuckDB with dbt | no |
| `layers` | Validate the layers; draft setup D's layer only if it is missing | only to draft |
| `experiment` | Ask, validate, execute and score every cell of the grid | yes, unless cached |
| `report` | Tables, figures and `summary.md` under `results/<run>/` | no |

Model calls cost money. Every reply is cached in `cache/llm/`, so an interrupted run resumes where
it stopped, and `llm.budget_usd` in the run config is a hard cap across runs. Add `LIMIT=5` for a
run on the first five questions; its output is kept apart from full results. A run whose config
names a freeze tag refuses to start unless the question file matches that tag.

```sh
make all CONFIG=configs/smoke.yaml      # one month, 2 development questions, 4 calls
make experiment CONFIG=configs/dev.yaml # 20 development questions, 140 calls, about $0.35
uv run aeroverse probe                  # one tiny call per model to check the key
```

## Data

The full run uses the BTS Reporting Carrier On-Time Performance files for 2008, 2024 and 2025
(36 months, 21 million flights) and four BTS lookup tables. Raw files take about 1.0 GB and the
Parquet output about 0.4 GB. The first download took about 11 minutes; speed depends on the BTS
server. No data is committed to this repository.

```sh
make data ingest                            # all 36 months
make data ingest CONFIG=configs/smoke.yaml  # one month (January 2025)
```

- **Checksums.** The SHA-256 of every raw file is pinned in `contracts/raw_files.sha256`. A file
  that does not match stops the run. If BTS has republished a file and you accept the new version,
  run `uv run aeroverse data --repin` and review the manifest diff.
- **Quality contracts.** `contracts/*.yaml` declare column types and rules. Bad rows are written to
  `data/parquet/quarantine/` and counted in `data/parquet/manifest.json`. A file with too many bad
  rows fails the load, and the previous dataset is left as it was.
- **Reruns.** Verified files are not downloaded again and unchanged months are not rebuilt.

## Layout

| Path | Contents |
| --- | --- |
| `src/aeroverse/` | The Python package |
| `layers/` | Semantic layers (curated, drafted, reviewed) and the review log |
| `questions/` | Development and test questions |
| `contracts/` | Data-quality contracts |
| `configs/` | One YAML file per run |
| `results/` | One JSONL file per run, with tables and figures beside it |
| `docs/` | [Architecture](docs/architecture.md), [business rules](docs/business_rules.md), [analysis plan](docs/analysis_plan.md), [tuning log](docs/tuning_log.md), [progress](docs/PROGRESS.md) |
| `tests/` | Unit tests |

## Licence

[MIT](LICENSE)
