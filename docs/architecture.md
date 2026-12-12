# Architecture and method

Numbers in brackets refer to [references.md](references.md). Results are not repeated here: they are
in [results/final/writeup/numbers.md](../results/final/writeup/numbers.md).

![The four zones of AeroVerse](figures/architecture.png)

## 1. Architecture: four zones

### Zone 1: build the data (once per data load)

BTS on-time performance files [11] for 2008, 2024 and 2025 (36 months, about 21.1 million flights)
and four lookup tables are downloaded, checked and loaded into DuckDB [14]. A dbt project [15, 16]
builds a star schema: `fact_flight`, `dim_airport`, `dim_carrier`, `dim_date` and
`dim_cancel_reason`.

- **Download** (`ingest/download.py`): each file is fetched to a temporary name, checked (length,
  readable archive, expected header) and compared with its pinned SHA-256 before it appears under
  its final name. Transient errors are retried with backoff.
- **Load** (`ingest/load.py`): all raw files are verified first. The Parquet dataset, partitioned by
  year and month, is built in a staging directory and swapped into place only when every file
  passes.
- **Quality contracts** (`ingest/contracts.py`): YAML contracts are checked in DuckDB. A row that
  breaks an "error" rule is quarantined; a row that breaks a "warn" rule is kept and counted
  ([load report](load_report.md)).
- **Marts** (`marts/`): `fact_flight` is keyed to carriers by DOT ID, so a reused code cannot merge
  two airlines. A build is skipped when the data and the models are unchanged.
- **Cross-check** (`ingest/crosscheck.py`): an optional comparison with an independently published
  aggregate of the same reporting [12].
- **Defect test** (`ingest/defects.py`): damages real rows in 33 known ways and counts what the
  contracts flag, so that a passing contract means something.

### Zone 2: meaning, kept in Git

A semantic layer in YAML, in the tradition of [8, 9, 10], defines the tables, metrics (exact
formulas and null handling), dimensions, synonyms, legal join paths and business rules, mapped to
the physical tables. Its structure is checked with Pydantic [18]; an invalid file stops the program
at startup, naming the file, entry and field.

- **Curated layer** (`layers/curated/`): 37 entries written from the
  [business definitions](business_rules.md) by an AI engineering assistant working with the authors.
  The choices among reasonable readings are listed in [judgement_calls.md](judgement_calls.md).
- **Drafted layer** (`layers/drafted/`): 66 entries drafted by `gemini-3.8-flash` in a single call
  that saw the schema, the column notes and a data profile, and no questions, business definitions
  or curated layer (prompt in `layers/drafted/prompt_used.txt`).
- **Reviewed layer** (`layers/reviewed/`): the draft after eight fixes that touched 11 entries,
  logged in `layers/review_log.csv`; 69 entries.
- **Retriever** (`layer/retriever.py`): fuzzy word matching [20] of the question against entry names
  and synonyms (threshold 85), with no embeddings or vector database. This is retrieval of context
  before generation, as in [4], made deterministic. It always includes the standing entries, adds
  what the matched entries require and the join paths to the tables they use, and returns at most
  25 entries. Each result records the ids used.
- **Drafter and review tools** (`layer/drafter.py`, `layer/review.py`): the current drafter works in
  three steps from the schema, column statistics and sample rows, without column notes, and every
  hand edit of its draft must be logged. Its draft in `layers/redraft/` was made after the final run
  and is **not** part of any published result.

### Zone 3: answer a question

Every setup runs the same steps:

1. The **context builder** (`context/builders.py`) assembles the text for the setup. It is the only
   code that differs between setups.
2. The **model** is called through a thin client (`llm/`) [17] with temperature 0 and JSON output
   `{reading, sql}`. Replies are cached on disk by request and repeat number.
3. The **validator** (`pipeline/validator.py`) uses SQLGlot [21] to require exactly one `SELECT` over
   known tables and, where the setup has a layer slice, only the layer's join paths.
4. The **executor** (`pipeline/executor.py`) runs it in a read-only DuckDB connection with external
   access off, a 30 s timeout and limits on memory, rows (1,000) and result size.
5. The answer is the rows, the SQL and the reading the model stated.

A reply that is not usable JSON gets one repair attempt. SQL that fails validation or execution gets
one retry with the error message. A call that never gets a reply is an infrastructure failure, not a
wrong answer.

The same steps serve one question from the command line (`aeroverse ask`) and a conversation in the
web app.

### The conversation around zone 3

The web app (`web/`, FastAPI and React, [34, 35, 36, 37, 38, 39]) is a chat. `chat/` wraps the
steps above without changing them:

1. **Understand** (`chat/understand.py`): a small model (`gemini-3.5-flash-lite`) reads the message
   against the last six turns and either rewrites it as a question that stands on its own, keeping
   the user's own terms so that the layer still decides what they mean, or replies to small talk.
2. **Query:** the unchanged pipeline answers that question, with refusal allowed.
3. **Explain** (`chat/narrate.py`, `chat/facts.py`, `chat/wording.py`): a writer model
   (`web.chat.writer_model`, `gemini-3.8-flash`) words the rows as an answer, observations and
   follow-up questions. It is given the shape of the result, extremes, gaps, sums and changes
   computed in code (including the change from the previous result), the cautions that apply (part
   of the time asked is not loaded, a thin base), the other readings of a term, and the last
   three replies. Each figure in the text must match, at the precision it is quoted in, a figure of
   the result, of those computations, of the question and its terms or of an earlier reply. The
   rules of `wording.py` (no stock phrase, no opening that repeats an earlier reply, no follow-up
   that repeats one, no column name, no background the data does not hold) are the same code that
   `aeroverse chat-trial` uses to count those habits over scripted conversations. A text that fails
   is asked for once more; if it still fails, a plain statement made from the cells replaces it.

The chat is not part of the experiment. Its replies are kept out of the published cache and are
deleted with the chat that used them (`web/replies.py`). The server listens on the local machine
only, asks for a session, limits requests and forbids framing (`web/security.py`).

### Zone 4: test it, outside the pipeline

Frozen questions with reference SQL feed an evaluation harness (`evalx/`) that produces results,
statistics and figures. Nothing in the pipeline reads the reference answers of test questions.

## 2. Method

### Question sets

- **Test:** 75 questions, 15 in each of five categories: simple, ambiguity, time, code reuse and
  geography. Written, with their reference SQL, by an AI agent isolated from the layer and the
  prompts, from the database schema and the business definitions; spot-checked by the authors; ten
  reworded before the freeze to state the shape of the answer. Frozen at git tag `test-freeze`.
- **Development:** 20 questions, four per category. All tuning used these.

The format follows the practice of public text-to-SQL benchmarks [1, 2, 3]: a question, a reference
query, and scoring by the result of running it.

### The six setups

D is reported twice, so there are seven columns.

| Setup | Context given to the model | Retriever | Join check |
| --- | --- | --- | --- |
| A | Bare schema: tables, columns and types | no | no |
| B | Schema with a note on every table and column | no | no |
| C | Bare schema and a structured slice of the curated layer | yes | yes |
| D-raw | The same, from the drafted layer | yes | yes |
| D-reviewed | The same, from the reviewed layer | yes | yes |
| E | Engineered instructions, schema with column notes, nine worked examples from the development set; no layer | no | no |
| F | Bare schema and the whole curated layer rewritten as running prose | no | no |

All setups share one system prompt, which fixes the output format: one `SELECT`, only listed tables
and columns, exactly the columns asked for, rates as percentages from 0 to 100 and averages rounded
to two decimals, counts as integers.

F is meant to separate information from structure. It differs from C in three ways at once: no
structure, the whole layer instead of a retrieved slice, and no join check.

### Run

Seven columns, 75 questions, 3 repeats and 2 models (`gemini-3.8-flash`, primary, and
`gemini-3.5-flash-lite`) [13]: 3,150 answers. Temperature 0, low thinking level, at most 4,096 output
tokens. The grid is ordered repeat by repeat, so a run stopped early still compares all setups on the
same questions. Each result records the git commit and hashes of the question file, data, layer and
request.

### Metrics

| Metric | Definition |
| --- | --- |
| Execution match (primary) | The query returns as many rows and columns as the reference query, with the same values. Counts must be equal; other numbers may differ by at most 0.005. Column names and column order are ignored; row order counts only where the question asks for an order |
| Exact match | The same query text after normalising formatting and keyword case |
| Valid | The query passed the checks and ran |
| Bad SQL, malformed, retried | Share of answers ending in unusable SQL or an unusable reply, and share needing a second attempt |
| Stable | Share of questions whose repeats all agree on right or wrong |
| Infrastructure failures | Calls with no reply; counted and left out of accuracy |
| Tokens and cost | Mean tokens and US dollars per answer, at the list prices in the run config |
| Latency | Seconds per answer with fresh calls, on five development questions; a dated measurement, separate from the accuracy run |

The harness also scores a strict match against the primary reference and refusal accuracy when a
question set has other valid readings or questions to be refused. The test set has neither.

### Statistics

The plan was fixed before the test run ([analysis_plan.md](analysis_plan.md)).

- The unit is the question. Its three repeats are averaged first.
- 95% percentile bootstrap intervals [7] resample questions (10,000 samples, seed 5130).
- Eight planned paired comparisons per model: C − A (H1); E − A and C − E (H2); F − E and C − F (H3);
  D-raw − B, C − D-raw and C − D-reviewed (H4).
- Paired tests are exact McNemar tests [5] on each question's majority verdict (right in more than
  half of the repeats), with Holm correction [6] over the eight comparisons of one model.
- H1 needs a difference of at least 20 points and a corrected p below 0.05. H4 reads "close" as
  within 5 points. For H2 to H4 the direction is read from the point estimate.
- H5 needs exact match at least 30 points below execution match. H6 expects the ambiguity, code reuse
  and geography categories to be the lowest, averaged over setups.

Computed with NumPy, pandas, SciPy and statsmodels [23, 24, 25, 26].

### Analyses made after the results were seen

All are descriptive and carry no test.

- **Type of ambiguity** (none, metric, time, entity, geography): tags in
  `questions/test_annotations.yaml`.
- **Exact against execution match** (`evalx/agreement.py`): how far the generated and the reference
  text can be brought together, and which clauses still differ.
- **Retrieval** (`evalx/retrieval.py`): recall and precision of the retrieved single-column
  dimensions against the columns the reference queries read.
- **Wrong-answer labels** (`evalx/failures.py`): rules compare what the generated and the reference
  query select and give one label: invalid SQL, unnecessary or missed refusal, wrong time window,
  wrong join, wrong entity, wrong denominator, or needs a manual label. Where several apply, the
  order is time window, join, entity, denominator. The rules are heuristics. The 24 answers no rule
  explained were labelled by hand (`questions/test_failure_labels.csv`), adding one label, wrong
  metric: the right flights with the wrong formula.

## Limitations

- The test questions were written by an AI agent, not by people who ask such questions. The curated
  layer, the prompts and the development questions were written by one AI engineering assistant.
- The test questions follow the same business definitions the curated layer was written from. The
  experiment measures whether the model applies agreed definitions, not whether they are the right
  ones.
- The review of the drafted layer was done by the same AI assistant that wrote the curated layer,
  and approved by the authors, so D-reviewed is informed by knowledge of C. The time it took was not
  recorded, and the fix categories were assigned afterwards.
- The published draft saw the column notes, which setup B also gets.
- Development accuracy of C, D-reviewed and F was at the ceiling before the test run.
- Scoring requires the exact output shape: an answer with an extra column is wrong.
- 75 questions cannot detect differences of a few points.
- One dataset and two models from one vendor.
- The business definitions do not cover every measure a user might ask for, such as departure-side
  rates.
- The chat's wording habits are counted on 24 scripted conversations (`chat-trial`); whether its
  replies are right was not evaluated. Its figure check cannot tell whether a sentence draws the
  right conclusion, and two wordings of an ambiguous question can be read over different
  denominators (the reply says which).

## Cross-cutting

- `config.py`: YAML run configs loaded into Pydantic models.
- `errors.py`: `DataError`, `LayerError`, `LLMError` and `ValidationError`.
- `logging.py`: structured logs, one JSON object per line.
- `cli.py` (Typer [22]): argument parsing only; make targets call these commands.
