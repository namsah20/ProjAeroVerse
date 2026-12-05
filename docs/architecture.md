# Architecture

AeroVerse has four zones. This describes the design; see [PROGRESS.md](PROGRESS.md) for what is built.

## 1. Build the data (once per data load)

Raw BTS files are downloaded and checksummed, loaded into Parquet partitioned by year and month,
checked against YAML data-quality contracts in DuckDB (bad rows are quarantined and counted), and
transformed with dbt into a star schema: `fact_flight`, `dim_airport`, `dim_carrier`, `dim_date`
and `dim_cancel_reason`.

- **Download** (`ingest/download.py`): each file is fetched to a temporary name, checked (length,
  readable archive, expected header) and compared with its pinned SHA-256 before it appears under
  its final name. Transient errors are retried with backoff.
- **Load** (`ingest/load.py`): all raw files are verified first. The dataset is built in a staging
  directory and swapped into place only when every file passes, so there is no partial load.
- **Contracts** (`ingest/contracts.py`): a row rule passes only if it is TRUE. "error" rows are
  quarantined; "warn" rows are kept and counted.

Output: `flights/year=Y/month=M/data.parquet`, `lookups/*.parquet`, `quarantine/` and
`manifest.json` (checksums and row counts per file).

Code: `ingest/`, `marts/`.

## 2. Meaning, kept in Git

A semantic layer in YAML defines metrics (exact formulas and null handling), dimensions, synonyms,
legal join paths, business rules and the mapping to physical tables. There is a curated layer
(setup C), an AI-drafted layer (setup D) and a review log. Invalid YAML fails at startup, naming
the file, entry and field.

Code: `layer/`. Data: `layers/`.

## 3. Answer a question (the same steps in every setup)

Question, context builder, model (temperature 0, JSON output, cached), SQL validator (one retry with
the error), DuckDB executor (timeout and row limit), then the answer with its SQL and the reading
used. The context builder is the only code that differs between setups.

Code: `context/`, `llm/`, `pipeline/`.

## 4. Test it (outside the pipeline)

Frozen questions with independently written reference SQL feed an evaluation harness that produces
results, statistics and figures. It sits outside the pipeline so that scoring cannot be tuned.

Code: `evalx/`. Data: `questions/`, `results/`.

## Cross-cutting

- `config.py`: YAML run configs loaded into Pydantic models.
- `errors.py`: `DataError`, `LayerError`, `LLMError` and `ValidationError`.
- `logging.py`: structured logs, one JSON object per line.
- `cli.py`: argument parsing only; make targets call these commands.
