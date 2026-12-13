# ProjAeroVerse

**Project AeroVerse: does a semantic layer beat a better prompt for text-to-SQL on messy US flight
data?**

Course project for CS 5130, Northeastern University.

## Purpose

Questions about flight data are ambiguous. Does an "on-time rate" count cancelled flights? Is
"winter 2025" one block of months or two? The carrier code OH belonged to Comair in 2008 and belongs
to PSA today. Is "New York" the state or the metro area, which includes Newark in New Jersey?

A **semantic layer** answers such questions once, at design time: version-controlled YAML with metric
formulas, dimensions, synonyms, legal join paths and business rules. This repository is an
end-to-end Python system over US Bureau of Transportation Statistics (BTS) on-time data, plus a
controlled experiment on whether that layer beats a better prompt, and whether a model can draft the
layer itself. The model, questions and database are the same in every run; only the context given to
the model changes.

## Task and why it matters

**Input:** a question in English about the flights. **Output:** one SQL query, its result and the
reading the model used, or a refusal.

```sh
uv run aeroverse ask "What is the cancellation rate for OH?" --setup C
# reading: ... resolving OH to the most recent carrier_key operating under that code
# result:  3.18          (the bare schema, setup A, merges every holder of the code: 3.20)
```

A wrong query rarely fails: in the final run every answer ran, and the bare schema was still wrong
about a third of the time. Definitions also change conclusions. Counting cancelled flights in the
2025 on-time rate changes the rank of 5 of 14 airlines. More examples, the design choices, failure
cases, edge cases, trade-offs and ethical risks: [docs/discussion.md](docs/discussion.md).

## Results

Execution accuracy on 75 frozen test questions, 3 repeats, in percent (run `final`, commit
`ef133f4`, 3,150 answers):

| Setup | Context given to the model | gemini-3.8-flash | gemini-3.5-flash-lite |
| --- | --- | --- | --- |
| A | Bare schema | 64.9 | 63.1 |
| B | Schema with column notes | 66.2 | 64.4 |
| C | Slice of the curated semantic layer, picked by a retriever | 92.9 | 92.0 |
| D-raw | Slice of a layer drafted by the model | 72.0 | 64.4 |
| D-reviewed | The drafted layer after eight logged fixes | 91.6 | 86.7 |
| E | Engineered prompt with few-shot examples, no layer | 90.2 | 87.1 |
| F | The curated layer's definitions as plain prose | 100.0 | 92.9 |

- C beats A by 28.0 and 28.9 points (Holm-corrected p < 0.001 on both models).
- C is 2.7 and 4.9 points above the strong prompt E; neither difference is significant.
- F is at least as accurate as C on both models, against the hypothesis that structure would add to
  the information alone.
- No answer matched the reference query text exactly, while execution accuracy reached 100%. The
  differences are mostly how dates are filtered and rows counted.
- All 34 wrong answers of C trace to an entry that was not retrieved (25) or a stored city name the
  layer does not list (9) ([failure cases](docs/discussion.md#failure-cases)).

Two checks made after the final run:

- **Ablation of the curated layer** (`make ablation`, 75 test questions, one model, one repeat):
  without the synonyms C falls from 93.3 to 74.7 and without the business rules to 80.0 (both
  significant); without the join paths, the dimensions or the metric readings no verdict changed
  ([table](results/final/ablation.md)).
- **A harder set of 39 questions** written by an isolated agent that saw only the schema and the
  definitions (`make experiment CONFIG=configs/hard.yaml`): A 53.8, B 53.8, C 84.6, D-raw 51.3,
  D-reviewed 87.2, E 84.6, F 89.7. The order of the main result holds, but the layer does not beat
  a strong prompt here (C and E tied; 39 questions are few). Two of its references were found to
  disagree with the written definitions; they are kept as frozen and reported
  ([summary](results/hard/summary.md)).

Full tables: [summary](results/final/summary.md), [numbers to cite](results/final/writeup/numbers.md),
[latency](results/final/latency.md). The curated layer, the prompts and the review of the drafted
layer are the work of an AI engineering assistant, approved by the authors; the test questions were
written by a separate, isolated AI agent. See [limitations](docs/architecture.md#limitations).

## Web app: converse with the flight data

```sh
make web        # builds the pages with Node.js, serves them and prints the link to open
```

Build the data first (`make all`). Node.js 20.19 or later (or 22.12 or later) is needed for this
target only.

![The chat: a follow-up understood in context, the answer, a data-coverage warning, other readings of the term, and the workings behind a disclosure](docs/figures/chat.png)

A chat in which follow-ups work. A conversation from the real data:

> **Which airline had the worst on-time arrival rate in 2025?**
> Frontier, with 72.09 percent of completed flights arriving less than 15 minutes late.
>
> **and how did they do in 2008?**
> *Understood as: What was the on-time arrival rate for Frontier Airlines Inc. in 2008?*
> 79.3 percent, 7.21 percentage points higher than in 2025.
>
> **why was 2025 worse for them?**
> *Understood as: What are the causes of delay for Frontier Airlines Inc. in 2025 and in 2008?*
> The share of late-aircraft delay went from 22.95 percent of delay minutes in 2008 to 50.31
> percent in 2025, while that of the National Aviation System fell from 43.64 to 18.99 percent.

(The replies are shortened here. The delay-cause shares show how the mix of delay minutes differs;
they do not prove why.)

Each message takes three steps:

1. **Understand.** A small model reads the message against the last six turns and rewrites it as a
   question that stands on its own, or answers small talk directly.
2. **Query.** The pipeline of the experiment answers that question under the chosen setup (the
   curated layer by default): context, model, validator, executor.
3. **Explain.** The result is worded as a short answer, up to two observations and three follow-up
   questions, by a stronger model than the one that reads the message. The wording step is given
   the shape of the result (one figure, a ranking, a series, shares, two rows to compare), the
   computations of code (extremes, gaps, sums and changes, and how the result differs from the one
   before), the cautions that apply (part of the time asked is not loaded, a thin base, another
   reading of the term) and what it already said, so that a reply fits its own result and its
   own conversation. Every figure in its text must match a figure in the result, in those
   computations, in the question's terms or in an earlier reply; a text that fails the checks is
   replaced by a plain statement of the result, built from the cells alone.

The same question always gives the same reply (temperature 0 and the cache). Different questions are
not worded alike because the wording is built from each result, and fixed rules enforce it: no
stock opener, no opening that repeats an earlier reply of the conversation, no follow-up that asks
what was asked or suggested before, no column names, no background such as "hub" that the result
does not show. `aeroverse chat-trial` runs 24 scripted follow-up conversations (`questions/chat_trial.yaml`,
kept apart from the test questions) through the chat and counts those habits with the same rules:

| Habit (54 messages) | Before | After |
| --- | --- | --- |
| Opens like an earlier reply of the conversation | 8.0% | 0.0% |
| Different openings among all replies | 70.0% | 89.1% |
| Follow-ups that ask what was asked before | 9.5% | 0.0% |
| Names the gap when the data lacks part of the time asked | 0% (of 2) | 100% (of 1) |
| Replies whose wording was replaced by the plain result | 0.0% | 2.1% |

The counts say nothing about whether a reply is right; the transcripts are beside them in
`results/extended/chat_trial/`. Two wordings of one question can still differ in figures when the
question is open to two readings ("the share of flights that landed late" over completed flights
or over all scheduled ones); the reply then says which reading it used, and buttons under the
answer answer the question again, in place, with each reading the curated layer set aside for the
metrics and rules it used. The two results are shown side by side with a line saying whether they
agree (the same figure, the same order, the same leader, or none of these). Only a reading the
layer offered for that answer is accepted.

When the model's query names a winner without its figure (`ORDER BY` a measure, `LIMIT 1`), the
chat runs the same query again with the measure selected and the next four rows, and words the
reply from that, as long as the winner still comes first. The query as the model wrote it stays
under "How I got this", and the experiment scores only the query as written.

| Page | Shows |
| --- | --- |
| Chat | The conversation, with a chart or table (bars largest first on request, every row copied as CSV), other readings answered side by side, a thumb up or down with a note (kept in the local history), "How I got this" (reading, SQL, layer entries, cost), the same question under another setup, and saved and recent chats. The welcome names the loaded years; the Data quality page shows them month by month. The setup and model are under "Experiment settings" below the message box. |
| Semantic layer | The curated, drafted and reviewed layers, searchable |
| Data quality | Rows read, quarantined and loaded, overall and for each month; the agreement with the published BTS delay-cause table by year (after `make crosscheck`); and the contract rules |
| Evaluation | The published run and the harder set: accuracy, planned comparisons, categories, the ablation of the layer, and every question with each setup's SQL |

![The Evaluation page: execution accuracy of every setup with its 95% interval, for both models, and a switch to the harder question set](docs/figures/evaluation.png)

The chat is built on the pipeline but is not part of the experiment. Its wording habits are counted
by the trial above; whether its replies are right has not been evaluated. The figure check catches
invented numbers, not a wrong reading of the question or a sentence that draws the wrong conclusion
from right numbers: "Understood as" and "How I got this" are there to be checked. A new message costs about three model calls (well under one US cent) under the same budget cap; repeated ones are replayed free, and no key is needed to browse.
New replies are stored in `cache/adhoc/`, apart from the published cache, and history in
`cache/web/`, all on your machine. Deleting a chat also deletes the stored replies that no other
chat uses. Messages, and the result rows the reply is worded from, are sent to Google's API.
Settings are in the `web` section of the run config.

### What protects the local app

- It listens on the loopback address only, serves only local host names and accepts changes only
  from local pages.
- The API needs a session cookie, set by opening the link printed at start. The link stays the
  same across restarts (kept in a git-ignored file only you can read) until
  `make web NEW_SESSION=1` replaces it. (With `npm run dev`, open the same path on port 5173.)
- Requests that can cost money are limited to 30 a minute, and a request body to 32 KB.
- Responses forbid framing by other pages and loading anything from elsewhere.
- Generated SQL must be one `SELECT` over the mart tables, may not read database settings, and
  runs read-only with limits.

### Online

The chat also runs online, on a free Oracle Cloud machine behind HTTPS. **For graders, the link is
in the report (§6).** It is shared privately, not in this repository, since every question spends
the shared free allowance. Visitors see a short note on what the demo cannot do (`web.notice`):

- it uses `gemini-3.5-flash-lite` on Google's free tier, so answers can differ from the published
  accuracy;
- about 160 new questions a day are shared by all visitors, and past that the chat says so until
  midnight Pacific time;
- everyone with the link sees the same chats.

[`deploy/`](deploy/) holds the image and Caddy as the HTTPS proxy,
[`configs/public.yaml`](configs/public.yaml) the settings, and [docs/deploy.md](docs/deploy.md)
the steps.
- **Access:** online, it serves only its public name and sends the session cookie over HTTPS only.
- **Cost:** the key comes from a Google project without billing, so nothing can be charged. The
  site also keeps a $5 spend cap of its own.
- **From a laptop:** `make share` serves the same chat through a free Cloudflare tunnel.

## Architecture

```text
 1 BUILD THE DATA    BTS files -> checksums and contracts -> Parquet -> dbt -> DuckDB marts
                                                                                    |
 2 MEANING IN GIT    curated layer (C, F) | drafted layer (D-raw) -> reviewed       |
                                          |                                         |
 3 ANSWER            question -> context builder -> model -> validator -> executor -> answer
                                (one per setup)     temp. 0,  one retry    timeout,
                                      ^             cached                 row limit
                                      |                                             |
 4 TEST (outside)    frozen questions + reference SQL -> harness <------------------+
                                                         -> statistics, tables, figures
```

Diagram as an image: [docs/figures/architecture.png](docs/figures/architecture.png). Details and
method: [docs/architecture.md](docs/architecture.md).

## Repository layout

| Path | Contents |
| --- | --- |
| `src/aeroverse/ingest/` | Download, load, data-quality contracts, cross-check |
| `src/aeroverse/marts/` | dbt project for the star schema |
| `src/aeroverse/layer/` | Layer specification, loader, retriever, drafter, review |
| `src/aeroverse/context/` | One context builder per setup, and the prompts |
| `src/aeroverse/llm/` | Model client, response cache and its archive |
| `src/aeroverse/pipeline/` | Answering a question: validator, executor, notes on missing periods |
| `src/aeroverse/evalx/` | Questions, scoring, statistics, runner, reports, figures |
| `src/aeroverse/chat/` | The conversation around the pipeline: follow-ups, wording, figure check |
| `src/aeroverse/web/`, `frontend/` | Web app: HTTP layer, saved chats, and the React pages |
| `deploy/` | The chat online: image, Compose file and HTTPS proxy ([docs/deploy.md](docs/deploy.md)) |
| `src/aeroverse/cli.py` | Command line; argument parsing only |
| `layers/` | Semantic layers (curated, drafted, reviewed) and the review logs |
| `questions/` | [Question files](questions/README.md), ambiguity tags and hand labels |
| `contracts/` | Data-quality contracts and pinned checksums |
| `configs/` | One YAML file per run |
| `results/` | One JSONL file per run, with tables and figures beside it; the response cache |
| `tests/` | Unit and end-to-end tests |
| `docs/` | [Architecture](docs/architecture.md), [discussion](docs/discussion.md), [business rules](docs/business_rules.md), [analysis plan](docs/analysis_plan.md), [judgement calls](docs/judgement_calls.md), [load report](docs/load_report.md), [references](docs/references.md) |

## Setup

Requires [uv](https://docs.astral.sh/uv/), GNU Make and about 4 GB of free disk space. uv provides
Python 3.11 and a project-local virtual environment.

```sh
uv sync                    # create .venv from uv.lock
cp .env.example .env       # only for new model calls: add GEMINI_API_KEY (never committed)
uv run pre-commit install  # optional: lint on every commit
```

Or in a container, with nothing installed but Docker:

```sh
docker build -t aeroverse .
docker run --rm aeroverse test                                     # the unit tests
docker run --rm -v "$PWD/data:/app/data" -v "$PWD/results:/app/results" aeroverse all
```

The image holds the locked environment, the code and the history, never a key. It runs the pipeline
and the tests; the chat is not served from it, because the chat listens on `127.0.0.1` only.

## Run everything with one command

```sh
make all CONFIG=configs/final.yaml
```

This runs `data`, `ingest`, `marts`, `layers`, `experiment` and `report` in order, with no manual
step. The model replies of the published runs are committed in `results/response_cache.tar.gz`, so
**reproducing them needs no API key and makes no model calls**. It downloads about 1.0 GB from the
BTS server, rebuilds the data, scores the cached replies and regenerates `results/final/`. The new
records carry the commit you ran; the scores are those of the published run.

### Individual targets

| Target | Does | Needs an API key |
| --- | --- | --- |
| `make data` | Download raw BTS files and verify checksums | no |
| `make ingest` | Parquet and data-quality contracts | no |
| `make marts` | Star schema in DuckDB with dbt | no |
| `make layers` | Validate the layers; draft setup D's layer only if it is missing | only to draft |
| `make experiment` | Ask, validate, execute and score every cell of the grid | only for replies not cached |
| `make report` | Tables, figures, wrong-answer labels and `summary.md` under `results/<run>/` | no |
| `make writeup` | High-resolution figures and `numbers.md` for the report and slides | no |
| `make latency` | Time answers to five development questions with fresh calls | only for cells not timed yet |
| `make crosscheck` | Reconcile flight totals with an independent aggregate | no |
| `make defects` | Damage real rows on purpose and count how many the data contracts catch | no |
| `make ablation` | Answer the test questions with the curated layer minus one part at a time | only for replies not cached |
| `make harness-check` | The evaluation harness run twice with a scripted model | no |
| `make web` | Build and serve the chat | only for new messages |
| `make share` / `make share-stop` | Share the chat from this machine over HTTPS ([docs/deploy.md](docs/deploy.md)) | only for new messages |
| `make secrets` | Look for API keys in the tracked files and every commit | no |
| `make audit` | Check locked Python and web dependencies for known vulnerabilities | no |

`writeup`, `latency`, `crosscheck`, `defects`, `ablation`, `harness-check`, `web`, `secrets` and `audit` are not
part of `all`. Apart from `audit`, each target runs the CLI command of the same name
(`uv run aeroverse --help`). Add `CONFIG=...` to choose a run config,
`LIMIT=5` for the first five questions (kept apart from full results) and `DRY_RUN=1` to `experiment`
to count calls and estimate cost.

## Usage examples

Ask one question, after the marts are built. A question that is not in the cache needs a key.

```sh
uv run aeroverse ask "How many flights were scheduled in 2025?" --setup C
uv run aeroverse ask "What was the ticket price to Boston?" --setup B --refusal
```

The answer is printed with the SQL and the reading the model used. `--refusal` lets the model refuse
a question the data cannot answer; `--check-columns` rejects unknown columns before running. Both
are off in the published runs.

Run an experiment from a config file:

```sh
uv run aeroverse run configs/final.yaml --dry-run   # count the calls and the cost; calls nothing
uv run aeroverse run configs/smoke.yaml             # one month, 2 development questions, 4 calls
uv run aeroverse run configs/dev.yaml               # 20 development questions, 140 answers
uv run aeroverse report --config configs/dev.yaml
```

`run` is the experiment step only, so build the data for that config first (`make data ingest marts
layers CONFIG=...`). Model calls cost money: `llm.budget_usd` in the run config is a hard cap across
runs.

To run on other months, copy a run config, change `source.periods` and the `paths`, and run
`make data ingest marts layers CONFIG=...`. Nothing else has to change
([tried on a month never loaded before](docs/discussion.md#new-data)).

Drafting a second layer for setup D and reviewing it by hand uses `draft`, `review-start` and
`review-apply` with `configs/redraft.yaml`.

## Tests

```sh
make test    # pytest with coverage; fails under 80%
make lint    # ruff lint and format check
```

Tests use small fixture files and a scripted model. Network connections are blocked, so no test can
call a real API. The same two commands, and the build of the web pages with type checking
(`make frontend`), run in GitHub Actions on every push, as do `make secrets` and `make audit`.

## Engineering

### Automation

- `make all` goes from nothing to the report without a manual step. Targets are idempotent: verified
  downloads are skipped, unchanged months and marts are not rebuilt, cached replies are not paid for
  again.
- CI installs from the lock file, lints and tests on every push; pre-commit runs the same linter.

### Modularity

- One package per concern (`ingest`, `marts`, `layer`, `context`, `llm`, `pipeline`, `evalx`,
  `chat`, `web`).
  Modules pass typed objects (Pydantic models and dataclasses) and share no global state.
- Paths, model names, prices and limits come from YAML run configs. The CLI parses arguments and
  calls the package.
- The context builder is the only code that differs between setups. The model and the clock are
  passed in, which is how tests replace them.
- Scoring sits outside the answering pipeline, so it cannot be tuned to a setup.

### Reproducibility

- Locked dependencies (`uv.lock`), pinned model ids, temperature 0.
- SHA-256 of every raw file pinned in `contracts/raw_files.sha256`.
- Every result record stores the git commit, whether the tree was clean, and hashes of the question
  file, data, layer and request.
- The test questions are frozen at git tag `test-freeze`; a run refuses to start if the file differs.
- The response cache is committed. Bootstrap intervals use a fixed seed.
- Latency is the exception: it depends on the day and the machine, so it is a dated measurement.
- Reproduced from a fresh clone on a second machine (Ubuntu 26.04 in WSL2 on Windows 11, AMD Ryzen
  7 5800H) with no API key: `make all` took 22 minutes and every result table under
  `results/final/` was identical.

### Environment isolation

- `uv sync` builds a project-local `.venv` with Python 3.11.
- The API key lives only in the git-ignored `.env` and is read in one place, the model client.
  Pre-commit hooks refuse `.env` files and anything that looks like a key, and CI searches the
  whole history. CI actions are pinned to commits.
- Data, the database and the cache stay in git-ignored directories. Generated SQL runs in DuckDB
  with external access switched off and limits on time, memory, rows and result size.

### Error handling

- Typed errors `DataError`, `LayerError`, `LLMError` and `ValidationError`; the CLI prints a clear
  message and exits with a non-zero code.
- A failed download or checksum stops the run. The dataset is built aside and swapped in only when
  every file passes, so there is no partial load.
- Rows that break a quality rule are quarantined and counted
  ([load report](docs/load_report.md)).
- Invalid layer YAML fails at startup, naming the file, entry and field.
- Rate limits are retried with backoff and then recorded as infrastructure failures, which are left
  out of accuracy rather than scored as wrong. Malformed JSON gets one repair attempt, failing SQL
  one retry with the error.
- An interrupted run saves what it has and resumes from the cache. Spend is reserved against the
  budget cap before each call, from a ledger read afresh, so two processes share one cap. A call
  still in flight in the other process is not seen, so a limit at the provider is still advisable.
- Logs are structured, one JSON object per line.

## Data

The full run uses the BTS Reporting Carrier On-Time Performance files for 2008, 2024 and 2025
(36 months, about 21.1 million flights) and four BTS lookup tables. Raw files take about 1.0 GB and
the Parquet output about 0.4 GB. No data is committed to this repository.

- **More data, same results.** `configs/extended.yaml` adds 2019 to 2023 (52.8 million flights over
  96 months): winters from 2020 on are complete, and the chat can follow 2019 through the pandemic
  years (4.7 million flights in 2020 against 7.4 million in 2019) to 2025. It has its own Parquet
  files and database under `data/extended/` and its own copy of the contracts in
  `contracts/extended/`, identical except for a lower monthly minimum (May 2020 has 180,617 flights);
  a test keeps the copies in step. It shares the raw files, the checksum list and the response cache.
  The published run (`configs/final.yaml`), its data, questions and results do not change. Build it
  with `make data ingest marts crosscheck CONFIG=configs/extended.yaml`, and chat over it with
  `make web CONFIG=configs/extended.yaml`; the Evaluation page still shows the published run.
  Winter 2019 stays partly loaded (December 2018 is not in the data) and says so beside the answer.
- **Checksums.** A file that does not match its pinned hash stops the run. If BTS has republished a
  file and you accept the new version, run `uv run aeroverse data --repin` and review the diff.
- **Quality contracts.** `contracts/*.yaml` declare column types and rules. Bad rows go to
  `data/parquet/quarantine/` and are counted in `data/parquet/manifest.json`.
- **Do the contracts catch anything?** `make defects` takes one real month, damages 100 rows in each
  of 33 known ways (a wrong month, a flipped flag, an airport the lookup does not list, a repeated
  row, a swapped origin and destination) and counts what the contract flags. Result:
  [results/final/defects.md](results/final/defects.md). All 29 kinds of damage that a rule is meant
  to notice are caught every time and 4 that no row-level rule can see are not.
- **Cross-check.** Download `Airline_Delay_Cause.csv` from
  [Kaggle](https://www.kaggle.com/datasets/daryaheyko/airline-on-time-statistics-and-delay-causes-bts)
  into `data/external/`, then run `make crosscheck`. Result:
  [results/final/crosscheck.md](results/final/crosscheck.md). The copy used here ends in January 2025.

## References

Papers, products and libraries: [docs/references.md](docs/references.md).

## Licence

[MIT](LICENSE)
