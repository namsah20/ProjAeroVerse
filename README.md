# ProjAeroVerse

**Project AeroVerse: does a semantic layer beat a better prompt for text-to-SQL on messy US flight data?**

An end-to-end Python system over US Bureau of Transportation Statistics (BTS) on-time flight data,
plus a controlled experiment: the same model, questions and database in every run, with only the
context given to the model changing. Course project for CS 5130, Northeastern University.

**Status:** the final run on the 75 frozen test questions is done:
[results/final/summary.md](results/final/summary.md). The curated layer (C) beats the bare schema
(A) by 28 to 29 percentage points on both models, a strong prompt (E) comes within 3 to 5 points of
it, and the layer's definitions as plain prose (F) do at least as well as the structured layer. See
[docs/PROGRESS.md](docs/PROGRESS.md). Time per answer, measured separately on five development
questions: [results/final/latency.md](results/final/latency.md). The numbers in `results/dev/` are
tuning results.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and make. uv provides Python 3.11 and a project-local
virtual environment.

```sh
uv sync                    # create .venv from uv.lock
cp .env.example .env       # only for new model calls: add GEMINI_API_KEY (never committed)
uv run pre-commit install  # optional: lint on every commit
```

## Usage

```sh
make lint                                  # ruff lint and format check
make test                                  # pytest with coverage (no network, no API calls)
make all CONFIG=configs/final.yaml         # data, ingest, marts, layers, experiment, report
make harness-check                         # the evaluation harness with a scripted model, no calls
uv run aeroverse --help                    # the same steps as CLI commands
```

## Reproducing the published results

The model replies of the development and final runs are committed in
`results/response_cache.tar.gz`. A run unpacks it into `cache/llm/`, so this needs no API key and
makes no model calls:

```sh
make all CONFIG=configs/final.yaml
```

It downloads about 1.0 GB from the BTS server, rebuilds the data and marts, scores the cached
replies and regenerates `results/final/`. If BTS has republished a file since the checksums were
pinned, the run stops and names it. A changed prompt, model or setting is not in the cache and does
need a key. `uv run aeroverse pack-cache` rewrites the archive after new calls.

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
[docs/business_rules.md](docs/business_rules.md). Where those definitions pick one of several
reasonable readings, the choice and the alternatives are listed in
[docs/judgement_calls.md](docs/judgement_calls.md).

Wrong answers are labelled by rules (wrong time window, join, entity or denominator, invalid SQL,
refusal) in `results/<run>/failures.csv`. The rules are heuristics, and answers they cannot explain
are left for labelling by hand in `questions/test_failure_labels.csv`. The breakdown by type of
ambiguity uses tags added after the results had been seen, so it is exploratory.

## Running it

| Step | Does | Needs an API key |
| --- | --- | --- |
| `data` | Download raw BTS files and verify checksums | no |
| `ingest` | Parquet and data-quality contracts | no |
| `marts` | Star schema in DuckDB with dbt | no |
| `layers` | Validate the layers; draft setup D's layer only if it is missing | only to draft |
| `experiment` | Ask, validate, execute and score every cell of the grid | only for replies not cached |
| `report` | Tables, figures, wrong-answer labels and `summary.md` under `results/<run>/` | no |
| `crosscheck` | Optional: reconcile flight totals with Kaggle's aggregates (not part of `all`) | no |
| `latency` | Optional: time answers to five development questions with fresh calls (not part of `all`) | only for cells not timed yet |
| `ask` | Optional: answer one question of your own (CLI only) | only for replies not cached |
| `draft`, `review-start`, `review-apply` | Optional: make a second draft of setup D's layer and review it by hand (CLI only, `configs/redraft.yaml`) | only `draft` |

Model calls cost money. Every reply is cached in `cache/llm/`, so an interrupted run resumes where
it stopped, and `llm.budget_usd` in the run config is a hard cap across runs. Add `LIMIT=5` for a
run on the first five questions; its output is kept apart from full results. A run whose config
names a freeze tag refuses to start unless the question file matches that tag.

To try one question, after the marts are built:

```sh
uv run aeroverse ask "How many flights were scheduled in 2025?" --setup C
```

`--refusal` lets the model refuse a question the data cannot answer, and `--check-columns` rejects
unknown columns before running. Both are off in the published runs.

```sh
make experiment DRY_RUN=1               # count the calls and estimate their cost
uv run aeroverse draft --dry-run        # what a second layer draft would cost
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
- **Load report.** Each ingest writes `data/parquet/load_report.md`; the full-range copy is
  [docs/load_report.md](docs/load_report.md).
- **Cross-check.** Download `Airline_Delay_Cause.csv` from
  [Kaggle](https://www.kaggle.com/datasets/daryaheyko/airline-on-time-statistics-and-delay-causes-bts)
  into `data/external/`, then run `make crosscheck`. Result:
  [results/final/crosscheck.md](results/final/crosscheck.md). The copy used here ends in January 2025.

## Layout

| Path | Contents |
| --- | --- |
| `src/aeroverse/` | The Python package |
| `layers/` | Semantic layers (curated, drafted, reviewed) and the review log |
| `questions/` | [Question files](questions/README.md), ambiguity tags and hand labels |
| `contracts/` | Data-quality contracts |
| `configs/` | One YAML file per run |
| `results/` | One JSONL file per run, with tables and figures beside it |
| `docs/` | [Architecture](docs/architecture.md), [business rules](docs/business_rules.md), [analysis plan](docs/analysis_plan.md), [judgement calls](docs/judgement_calls.md), [tuning log](docs/tuning_log.md), [load report](docs/load_report.md), [progress](docs/PROGRESS.md) |
| `tests/` | Unit tests |

## Licence

[MIT](LICENSE)
