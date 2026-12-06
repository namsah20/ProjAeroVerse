# Task, design choices and discussion

Numbers about accuracy and cost are from run `final` (commit `0154c5f`); the full tables are in
[summary.md](../results/final/summary.md). The analyses of failures, retrieval and exact match were
made after the results had been seen. They are descriptive, and nothing was tuned on them.

## The task

**Input:** a question in English about US domestic flights in 2008, 2024 and 2025.
**Output:** one SQL query, its result, and the reading of the question the model used; or a refusal
when the data cannot answer.

| Question | Bare schema (A) | Curated layer (C) | Reference | What decided it |
| --- | --- | --- | --- | --- |
| What is the cancellation rate for OH? | 3.20 | 3.18 | 3.18 | The code OH has had more than one holder. A merged them all; the layer says a code without a year means its latest holder |
| How many flights did OH schedule in 2008? | 197,607 | 197,607 | 197,607 | Nothing is ambiguous, and both are right |
| How many flights were scheduled from Los Angeles to San Francisco in 2024? | | 11,526 | 46,570 | C is wrong: the rule that a city means its metropolitan area was not retrieved |

The first row is gemini-3.8-flash, first repeat. It is also why comparison is strict: 3.20 is not
3.18.

## Why it matters

A wrong query here does not fail. In every setup, 100% of final answers parsed and ran, while the
bare schema returned a wrong result for about a third of them. Someone reading the number has no
signal that it is wrong.

The definitions also decide who looks bad. Counting cancelled flights in the denominator of the 2025
on-time rate changes the rank of 5 of the 14 airlines: Envoy Air is 4th when only completed flights
count and 7th when all scheduled flights count; United moves from 7th to 5th. An airline, an airport
authority or a journalist comparing carriers needs one agreed definition, written down where it can
be reviewed. That is what the semantic layer is: definitions as a version-controlled artefact, so
that a change of meaning is a reviewed change to a file.

## Representation and model choices

| Choice | Alternative | Why |
| --- | --- | --- |
| The layer is typed YAML (metrics, dimensions, joins, rules) | Free text in the prompt | It can be validated at startup, diffed, retrieved in part and used to check joins |
| Retrieval by fuzzy word matching | Embeddings and a vector database | Deterministic, no extra model, and every miss can be read from the synonym list |
| A hosted model at temperature 0, JSON output | A model trained or tuned for this schema | The question is about context, so the model is held fixed |
| Rules around the model: a validator, a read-only executor, one retry | Trusting the generated SQL | Generated SQL is untrusted input |
| Airlines keyed by DOT ID | Keyed by two-letter code | Codes are reused; the ID is not |
| Results compared by value, numbers strictly | A tolerance | A 1% tolerance once accepted 76.32 for 77.00 |

## Failure cases

The curated layer (C) gave 34 wrong answers of 450 over both models. Each was read.

| Cause | Wrong answers | Example |
| --- | --- | --- |
| A needed entry was not retrieved: city market | 18 | "from Boston", "from San Francisco", "from Los Angeles to San Francisco": the synonym list names five cities and not these, so the model filtered one airport or a city name |
| A needed entry was not retrieved: direction of travel | 3 | "delay rate for flights at DEN": the rule that "at" means departures was missing, and the model read the *arrival* delay rate as arrivals (18.65 against 22.77) |
| A needed entry was not retrieved: operated flights | 4 | "How many flights did Southwest actually fly": the synonym is "actually flew" |
| The entry was retrieved, but not the stored value | 9 | "into Washington, DC": the model filtered on `'Washington, DC'`; the stored name is `'Washington, DC (Metropolitan Area)'`, so the result was empty |

In none of the 34 did the model have both the definition and the value and ignore them. The whole
layer as plain prose (F) has no retrieval step, and answered every one of these correctly on
gemini-3.8-flash. That is the most likely reason F beat C.

Two fixes follow, and neither was applied, because both were found on test questions: derive city
synonyms from the data instead of listing a few, and give the model the distinct values of
low-cardinality name columns. They need a new question set to be tested fairly.

Without a layer the failures are different in kind. On gemini-3.8-flash, 41 of the bare schema's 79
wrong answers select the wrong airlines or airports, 21 use the wrong denominator and 12 the wrong
time window (heuristic labels, [failures.csv](../results/final/failures.csv)). The model writes
valid SQL for a reading nobody agreed to.

## Retrieval

Scored on the dimensions that stand for one column ([definition](../src/aeroverse/evalx/retrieval.py)):
the curated retriever found 65.3% of the dimensions the reference queries need, with precision
76.2%. On gemini-3.8-flash, accuracy was 96.8% on the 31 questions where every needed dimension was
retrieved and 75.9% on the 18 where one was missed. The measure does not cover metrics or rules, and
some misses are harmless (an airport code is easy to find without its entry).

## Exact match against execution match

Not one of the 2,539 correct answers has the same text as the reference query. Ignoring output and
table names and the order of conditions and joins, at most 6.9% of any setup's correct answers
become identical (setup E on gemini-3.8-flash). The remaining differences are choices that do not
change the result:

- **Dates.** The reference queries apply `year(flight_date)`; the models usually join `dim_date`.
  This differs in 69% to 92% of correct answers.
- **Counting.** The curated layer defines a count as `count(fact_flight.flight_date)`, and models
  copy it where the reference writes `count(*)`: 59% to 72% of correct answers of the layer setups,
  against 2% for the strong prompt, whose examples use `count(*)`.
- **Conditions, outputs and shape.** Filters are phrased differently (`ILIKE '%Southwest%'` for the
  full legal name), and one side uses a subquery or CTE in about 10% to 18% of cases.

So exact match measures the habits of whoever wrote the reference. It is reported because it was
planned (hypothesis H5), and is not used to rank anything.

## Edge cases

| Case | What the system does |
| --- | --- |
| A period is only partly loaded: "winter 2024" needs December 2023 (complete in `configs/extended.yaml`; "winter 2023" is partial there) | The query runs and counts the months it has; the app and `aeroverse ask` say so beside the answer |
| A year that is not loaded | The same kind of note |
| 2008 and 2024 on one axis | Drawn as bars, not joined by a line |
| A reused airline code | Resolved by DOT ID; the layer defines a code without a year |
| Cancelled flights have no arrival delay | Metrics state their null handling; "late" is NULL, not false, when unknown |
| A result with only NULL values | The chat says nothing matched instead of wording a number |
| The question cannot be answered from the data | The chat allows the model to refuse; the experiment did not score refusals |
| SQL that is invalid, slow, huge or not a single SELECT | Rejected with the reason, retried once, then reported as a failed answer |
| A reply that is not JSON | One repair attempt |
| The model service is rate limited or down | Retried with backoff, then counted as an infrastructure failure, not a wrong answer |
| A corrupt, truncated or changed download | The load stops with the file named; nothing partial is saved |
| A row that breaks a quality contract | Quarantined and counted (6 of 21.1 million flights rows read) |

## Performance against complexity

| Context | What has to be built and kept | Accuracy, flash / lite | USD per answer, flash / lite |
| --- | --- | --- | --- |
| A: schema | nothing | 64.9 / 63.1 | 0.00179 / 0.00052 |
| B: column notes | notes | 66.2 / 64.4 | 0.00298 / 0.00072 |
| E: strong prompt | instructions and nine examples | 90.2 / 87.1 | 0.00250 / 0.00113 |
| F: definitions as prose | definitions | 100.0 / 92.9 | 0.00291 / 0.00135 |
| C: layer and retriever | definitions, schema, loader, retriever | 92.9 / 92.0 | 0.00180 / 0.00085 |

At this size (37 entries) the simplest thing that carries the definitions works best: plain prose.
The structured layer costs about 38% less per answer than prose on gemini-3.8-flash, and can be
validated and checked, but its retriever is also where its errors come from. Whether retrieval pays
off as definitions grow to hundreds of entries was not tested. Column notes alone (B) did not help:
what was missing was agreed meaning, not description.

The smaller model with the curated layer scored 92.0 against 92.9 for the larger one, at less than
half the cost per answer.

## Efficiency

Measured on an Apple M3 with 16 GB of memory on 2026-12-05, on the full 36 months:

| Step | Wall time | Peak memory |
| --- | --- | --- |
| `ingest` from the downloaded files (21.1 million rows, lookups included) | 76 s | 2.1 GB |
| `marts` | 9 s | 3.4 GB |
| `data`, `ingest`, `marts` again with nothing changed | about 1 to 2 s each | |
| The 75 reference queries, warm | median 19 ms, 95th percentile 44 ms, slowest 51 ms | |

Storage: 1.0 GB of downloaded archives, 409 MB of Parquet, 750 MB of database. A query is limited to
2 GB of memory, 30 s, 1,000 rows and a million characters of text. Re-running every distinct query
of the final run under these limits changed no verdict. An answer takes seconds because of the
model: see [latency](../results/final/latency.md).

## New data

Pointed at a month it had never loaded (December 2023, set as the only period in a copy of the run
config), `data`, `ingest`, `marts` and `layers` ran without any other change: 570,394 flights
loaded, none quarantined, all layers valid against the new database, in under two minutes including
the download. A new file's checksum is pinned the first time it is verified; later downloads must
match it. A change in the columns BTS publishes would stop the load with an error.

## Ethical considerations

**Over-reliance on confident answers.** The main risk: a fluent answer with a number invites trust,
and every wrong answer here came from SQL that ran. Mitigations built: the reading and the SQL are
shown with each answer, the definitions that were used are listed, the model may refuse, partly
loaded periods are pointed out, and the chat checks that every figure it quotes occurs in the result
or in a computation on it. Remaining risk: that check cannot tell whether a sentence draws the right
conclusion, and the chat's replies were counted for wording habits only, not judged for being right.
It should support a decision, not make one.

**Unfair comparisons of airlines and airports.** A choice of denominator, season or code holder can
move a company up or down a ranking, or attribute one airline's record to another. Mitigations:
definitions are written down with the alternatives that were rejected
([judgement calls](judgement_calls.md)), they change only by a reviewed commit, and airlines are
identified by DOT ID. Delay and cancellation figures say nothing about fault: causes such as weather
and air traffic control lie outside the airline.

**Data leaving the machine.** The flight data is public and has no personal information, but
questions, and in the chat the result rows, are sent to Google's API, and the replies are cached on
disk. Deleting a chat deletes the stored replies that only it used; the other caches stay until
they are deleted by hand. A user should not type personal or confidential information. Use on
private data would need an agreement with the provider or a local model.

**Who wrote the test.** An AI assistant wrote the layer and the prompts, and a separate AI agent
wrote the test questions from the same business definitions. This can flatter the layer setups. It
is disclosed with the results, and a set written by people who ask such questions is the main
missing check.

## Limitations

See [architecture.md](architecture.md#limitations).
