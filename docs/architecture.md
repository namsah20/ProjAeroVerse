# Architecture

AeroVerse has four zones. Progress is tracked in
[PROGRESS.md](PROGRESS.md).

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

- **Cross-check** (`ingest/crosscheck.py`): optional comparison with an independently published
  aggregate of the same reporting. It only reads the dataset.
- **Marts** (`marts/`): a dbt project builds the star schema in DuckDB. `fact_flight` is keyed to
  carriers by DOT ID, so a reused code cannot merge two airlines. A build is skipped when the data
  and the models are unchanged.

Code: `ingest/`, `marts/`.

## 2. Meaning, kept in Git

A semantic layer in YAML defines metrics (exact formulas and null handling), dimensions, synonyms,
legal join paths, business rules and the mapping to physical tables. There is a curated layer
(setup C), an AI-drafted layer (setup D) and a review log. Invalid YAML fails at startup, naming
the file, entry and field.

- **Retriever** (`layer/retriever.py`): fuzzy matching of the question against names and synonyms.
  It is deterministic and needs no embeddings. Join paths are always included. The slice has a
  configured size cap, and each result records the ids of the entries used.
- **Drafter** (`layer/drafter.py`): drafts setup D's layer in three steps from the mart schema,
  column statistics and sample rows. It never sees questions, business rules or the curated layer.
  A draft is committed and never overwritten. The published results use an earlier single-call
  draft, which also saw the column notes (prompt in `layers/drafted/prompt_used.txt`).
- **Review** (`layer/review.py`): a person edits a copy of a draft; every change must be logged
  before the reviewed layer is written.

Code: `layer/`. Data: `layers/`.

## 3. Answer a question (the same steps in every setup)

Question, context builder, model (temperature 0, JSON output, cached), SQL validator (one retry with
the error), DuckDB executor (timeout and row limit), then the answer with its SQL and the reading
used. The context builder is the only code that differs between setups. `aeroverse ask` runs the
same steps for one question. Letting the model refuse and checking column names before execution
are config options, off in the published runs.

- **Model client** (`llm/`): the only reader of the API key. Replies are cached by request and
  repeat number; rate limits are retried with backoff; a reply from another model than the one
  asked for stops the run; spend is reserved against a hard budget before each call. Identical
  requests made at the same time are sent once. A committed archive of the replies
  (`llm/archive.py`) lets a fresh clone replay the published runs without a key.
- **Validator and executor** (`pipeline/`): one read-only SELECT over known tables and columns,
  using the layer's join paths where the setup has them. DuckDB runs it with external access off.
- **Failures:** malformed JSON gets one repair attempt, failing SQL one retry with the error, and
  an unreachable model counts as an infrastructure failure, not a wrong answer.

Code: `context/`, `llm/`, `pipeline/`.

## 4. Test it (outside the pipeline)

Frozen questions with independently written reference SQL feed an evaluation harness that produces
results, statistics and figures. It sits outside the pipeline so that scoring cannot be tuned.

- **Runner:** the grid is ordered repeat by repeat and question by question, so a run stopped
  early still compares all setups on the same questions. Each result records the git commit, the
  question-file, data, layer and prompt hashes.
- **Scoring:** execution match with strict numeric comparison, and exact query-text match. A
  question may list other valid readings, scored beside a strict match against the primary one, or
  require a refusal.
- **Wrong answers** (`evalx/failures.py`): rules compare the dates, airlines, airports, joins and
  denominators that the generated and the reference query select, and label what differs.
- **Harness check** (`evalx/harness.py`): the whole harness run twice with a scripted model.
- **Latency** (`evalx/latency.py`): optional timing of a few development questions with fresh calls,
  since replayed replies cannot be timed.
- **Statistics:** questions are the unit; bootstrap intervals and paired exact McNemar tests with
  Holm correction, as fixed in [analysis_plan.md](analysis_plan.md).

Code: `evalx/`. Data: `questions/`, `results/`.

## Cross-cutting

- `config.py`: YAML run configs loaded into Pydantic models.
- `errors.py`: `DataError`, `LayerError`, `LLMError` and `ValidationError`.
- `logging.py`: structured logs, one JSON object per line.
- `cli.py`: argument parsing only; make targets call these commands.
