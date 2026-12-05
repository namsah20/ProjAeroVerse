# ProjAeroVerse

**Project AeroVerse: does a semantic layer beat a better prompt for text-to-SQL on messy US flight data?**

An end-to-end Python system over US Bureau of Transportation Statistics (BTS) on-time flight data,
plus a controlled experiment: the same model, questions and database in every run, with only the
context given to the model changing. Course project for CS 5130, Northeastern University.

**Status:** the `data` and `ingest` steps work. The later steps are placeholders that print
"not implemented yet", and there are no experiment results. See [docs/PROGRESS.md](docs/PROGRESS.md).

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
| `results/` | Run results and figures |
| `docs/` | [Architecture](docs/architecture.md) and [progress](docs/PROGRESS.md) |
| `tests/` | Unit tests |

## Licence

[MIT](LICENSE)
