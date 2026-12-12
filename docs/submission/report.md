---
pagetitle: "Project AeroVerse: final report"
lang: en
---

::: {.title}
Project AeroVerse: Does a Semantic Layer Beat a Better Prompt for Text-to-SQL on Messy US Flight Data?
:::

::: {.byline}
Naman Kumar Sahni, Sheshang Ramesh · CS 5130, Fall 2026 · Code: <https://github.com/namsah20/ProjAeroVerse>
:::

# 1. Summary

**Problem.** A language model can turn an English question into SQL that runs and is still wrong,
because the question has several readings. Does an "on-time rate" count cancelled flights? Is "winter
2025" December 2024 to February 2025? The carrier code OH was Comair in 2008 and is PSA Airlines
today. A *semantic layer* settles such questions once, in version-controlled files of metric
formulas, dimensions, synonyms, join paths and business rules [8–10].

**What we built.** An end-to-end Python system that downloads US Bureau of Transportation Statistics
(BTS) flight data [11], checks it, builds a star schema, answers questions through a model, scores
the answers, and lets a user converse about the data in a local web app. On it we ran a controlled
experiment: the same model, questions and database, with only the context given to the model changed.

**Data.** 21.1 million flights from 2008, 2024 and 2025; the chat can also use 2019 to 2023.

**Results** (75 frozen questions, 3 repeats, 2 models, 3,150 answers). The curated semantic layer
reached 92.9% execution accuracy on the main model against 64.9% for the bare-schema baseline (+28.0 points,
p < 0.001). Its lead over a carefully engineered prompt (90.2%) was small and not significant. The
same definitions written as plain text reached 100%. Removing one part of the layer at a time, only
the synonyms (−18.7 points) and the business rules (−13.3) mattered; join paths, dimensions and
recorded alternatives changed no answer. On a harder set of 39 questions the layer again beat the
bare schema (+30.8 points) and tied the strong prompt. **Does a semantic layer beat a better prompt?
Not on accuracy:** the written meaning made the difference, not the YAML structure, which only cut
cost per answer by 38%.

# 2. Task and why it matters

**Input:** a question in English. **Output:** one SQL query, its result and the reading the model
used, or a refusal.

| Question (input) | Bare schema | With the layer | Correct | What decided it |
|:----------------------|-------:|-------:|-------:|:------------------------------|
| What is the cancellation rate for OH? | 3.20 | 3.18 | 3.18 | Code reused; the layer takes its latest holder |
| Flights from Los Angeles to San Francisco in 2024? | 11,526 | 11,526 | 46,570 | Rule "a city is its metro area" not retrieved |

**Business value.** A wrong query rarely fails: every answer in our run executed, yet the bare
schema was wrong a third of the time. Definitions change conclusions: counting cancelled flights in
the 2025 on-time rate moves 5 of 14 airlines (Envoy Air from 4th to 7th).

**Starting point.** Our feasibility test earlier in the term (8.1 million flights, 93 questions, one
model, one run, partly tuned on its own questions) found 46% correct with the bare schema and 86% with
a semantic layer. Its data, questions and model differ, so the figures are not comparable with ours;
here we test whether such a gap survives frozen questions, repeats, two models and a strong prompt.

# 3. Data and preprocessing

36 monthly BTS Reporting Carrier On-Time Performance files and 4 lookup tables (about 1.0 GB
zipped CSV) [11]. Rows read: 7,009,726 (2008), 7,079,061 (2024), 7,001,619 (2025). The years were
chosen to make the ambiguities testable: 2008 for a reused carrier code, December 2024 for "winter
2025", and two complete recent years.

Pipeline: each file is checked and compared with a pinned SHA-256; 46 of its columns are typed under
a YAML **data-quality contract** run in DuckDB [14]; rows breaking an error rule are quarantined (6
rows: exact duplicates and missing required values) and rows breaking a warning rule are kept and
counted (for example 948 implausible scheduled durations). The output is Parquet partitioned by year
and month (0.4 GB). A dbt project [15, 16] builds `fact_flight` with dimensions for airport, airline,
date and cancellation reason. Airlines are keyed by government ID, not by the reusable code;
airports carry city market, state and US Census region. Local times are kept as local. Against an
independently published aggregate of the same reporting [12], 99.05% of compared
year-month-airline-airport cells agree exactly on flight counts. For the chat only, a second
configuration adds 2019 to 2023 (52.8 million flights; 98.08% of cells agree); the experiment is unchanged.

# 4. Architecture and method

**Answering.** A *context builder* (the only code that differs between setups) assembles the
prompt. The model returns JSON with its reading and SQL (temperature 0, cached on disk) [13, 17].
A validator [21] accepts exactly one `SELECT` over known tables and, with a layer, only its join
paths. A read-only executor with limits on time, memory, rows and result size runs it. Invalid JSON
gets one repair attempt, rejected SQL one retry with the error.

**Model choice and modules.** A hybrid: a hosted model [13] held to the layer's rules, the validator
and a deterministic retriever, without fine-tuning, so only the context changes; a stronger and a
cheaper model test the effect of size. Separate ingest, layer, context, llm, pipeline, evaluation and
web modules pass typed objects; settings come from config files.

**Representation.** The layer is typed YAML [18]; an invalid entry stops the program at startup,
naming file, entry and field. A deterministic retriever [20] picks the entries whose names or
synonyms fuzzily match the question, plus what they require: retrieval before generation [4] with no
embeddings, so every miss can be traced to a synonym list.

| Setup | Context given to the model |
|:------------------|:--------------------------------------------------------------------------|
| A (baseline) | Bare schema: tables, columns, types |
| B | Schema with a note on every column |
| C | Bare schema and a retrieved slice of the curated layer (37 entries) |
| D-raw / D-reviewed | The same, from a layer the model drafted (66 entries) / after 8 logged fixes |
| E | Strong prompt: engineered instructions, column notes, 9 worked examples; no layer |
| F | Bare schema and the whole curated layer as plain prose |

![Four zones: data is built once; meaning is kept in Git; every setup answers through the same steps; testing sits outside the pipeline.](../figures/architecture.png){.arch}

**Evaluation.** 75 test questions, 15 each of simple, ambiguity, time, code reuse and geography,
with reference SQL, in the style of text-to-SQL benchmarks [1–3]; written by an AI agent isolated
from the layer and prompts, and frozen at a git tag. All tuning used 20 separate development
questions. The main metric is **execution match**: same shape and values, counts exact, other
numbers within 0.005 (a 1% tolerance would accept 76.32 for 77.00). We also report exact text match,
validity, stability across repeats, latency, tokens and cost. Intervals are 95% bootstrap over
questions [7]; eight planned comparisons per model use exact McNemar tests [5] with Holm correction
[6]. The analysis plan was written before the test run.

**Application.** A local web chat [34–39] rewrites each follow-up as a standalone question, runs the
same pipeline and words the result; every quoted figure must match the result or values computed in
code. It adds the figure to a bare top pick, answers another recorded reading beside the first, takes
feedback, and shows the evaluation, ablation and loaded months. It was not part of the experiment.

# 5. Results

| Setup (execution accuracy, %) | gemini-3.8-flash (95% CI) | gemini-3.5-flash-lite (95% CI) | USD per answer (flash / lite) |
|:------------------------|:---------------------:|:---------------------:|:---------------------:|
| A bare schema (baseline) | 64.9 (54.2–75.1) | 63.1 (52.4–73.3) | 0.0018 / 0.0005 |
| B column notes | 66.2 (55.6–76.4) | 64.4 (53.8–74.2) | 0.0030 / 0.0007 |
| C curated layer | 92.9 (86.7–98.2) | 92.0 (85.3–97.3) | 0.0018 / 0.0009 |
| D-raw drafted layer | 72.0 (61.8–81.8) | 64.4 (53.8–74.7) | 0.0022 / 0.0009 |
| D-reviewed | 91.6 (84.9–96.9) | 86.7 (78.7–93.3) | 0.0020 / 0.0009 |
| E strong prompt | 90.2 (83.6–96.0) | 87.1 (79.6–93.3) | 0.0025 / 0.0011 |
| F layer as prose | 100.0 (100.0–100.0) | 92.9 (87.1–97.3) | 0.0029 / 0.0014 |

: Run `final`, commit `ef133f4`. All answers ran; there were no infrastructure failures.

| Hypothesis (recorded before the run) | Outcome, flash / lite |
|:------------------------------------------|:--------------------------------------------------------|
| H1 C beats A widely | Supported: +28.0 / +28.9, p < 0.001 |
| H2 E lies between A and C | Direction supported; C − E = +2.7 / +4.9, not significant |
| H3 F lies between E and C | **Not supported:** F was above C (by 7.1 / 0.9, not significant) |
| H4 D-raw between B and C; D-reviewed close to C | Supported on flash; **not on lite** (D-raw = B; gap 5.3) |
| H5 Exact match far below execution match | Supported: exact match 0.0 |
| H6 Ambiguity, code reuse and geography hardest | Supported |

| Accuracy by category, flash (%) | A | B | C | D-raw | D-rev. | E | F |
|:--|--:|--:|--:|--:|--:|--:|--:|
| simple | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| ambiguity | 66.7 | 64.4 | 91.1 | 77.8 | 93.3 | 95.6 | 100 |
| time | 68.9 | 57.8 | 100 | 73.3 | 93.3 | 100 | 100 |
| code reuse | 46.7 | 55.6 | 100 | 60.0 | 100 | 84.4 | 100 |
| geography | 42.2 | 53.3 | 73.3 | 48.9 | 71.1 | 71.1 | 100 |

**Failure cases (qualitative).** Without definitions, the model writes valid SQL for a reading nobody agreed to: of
the bare schema's 79 wrong answers (flash), rule-based labels, with 4 set by hand, put 41 on the
wrong airlines or airports, 22 on the wrong denominator, 12 on the wrong time window and 3 on the
wrong formula. We read all 34 wrong answers
of C over both models: **25 happened because a needed entry was never retrieved** (18 of them a city
that is not among the layer's few city synonyms) and **9 because the model guessed a stored value**
(`'Washington, DC'` for `'Washington, DC (Metropolitan Area)'`). The curated retriever found 65.3% of
the single-column dimensions the reference queries need (precision 76.2%); accuracy was 96.8% where
all were found and 75.9% where one was missed. F has no retrieval step, which is the likeliest
reason it beat C. We did not fix these on the test set.

**What each part of the layer is worth.** The planned ablation re-ran C (flash, one repeat, 93.3% in
full) with one part removed:

| Part removed | Accuracy | Difference (95% CI) | Right only with / without | p (Holm) |
|:-------------------------|:------:|:----------------------:|:-------------:|:------:|
| synonyms | 74.7 | −18.7 (−28.0 to −10.7) | 14 / 0 | < 0.001 |
| business rules | 80.0 | −13.3 (−22.7 to −5.3) | 11 / 1 | 0.025 |
| join paths, dimensions or readings | 93.3 | 0.0 each | 0 / 0 | 1.000 |

Without synonyms the retriever misses entries and the prompt loses its "also called" lines (time and
code reuse fell from 100% to 67%). Join paths reached the model in all 75 slices and still changed no
verdict: rules and table notes say the same. F's prose carries synonyms and rules without retrieval.

**A harder question set**, written after the main results by an isolated agent that saw only the
schema, the definitions and the database (39 questions: multi-step rankings, year-over-year change,
New York as city or state, 5 unanswerable; frozen before the run; flash, one repeat):

| Accuracy (%) | A | B | C | D-raw | D-rev. | E | F |
|:-------------------------|--:|--:|--:|--:|--:|--:|--:|
| all 39 | 53.8 | 53.8 | 84.6 | 51.3 | 87.2 | 84.6 | 89.7 |
| 37, without 2 faulty references | 56.8 | 56.8 | 89.2 | 54.1 | 91.9 | 89.2 | 94.6 |

The order holds: C beats A by 30.8 points (12.8 to 48.7, p = 0.025), D-raw ≈ B, D-reviewed ≈ C. C and
E tie, and no planned comparison among C, D-reviewed, E and F is significant. Two references
contradict the definitions (one counts cancelled flights as "flew"); the frozen file is unchanged.

**Exact against execution match.** None of 2,539 correct answers equals the reference text. Even
ignoring names and the order of conditions, at most 6.9% in any setup do. Queries differ in harmless
habits: joining the date table instead of applying `year()` (69–92%), and `count(column)` copied
from the layer's definitions where the reference writes `count(*)`.

**Performance against complexity.** F needs only the definitions written down and was the most
accurate. C needs a schema, loader and retriever; it was cheaper per answer (38% less on flash), can
be validated and checks joins, but its errors came from retrieval. Column notes (B) did not help.
With the layer, the smaller model scored 92.0 against 92.9 at under half the cost. Median latency was
2.6 s (flash) and 0.8 s (lite) in a small dated measurement; the database answers the reference
queries in 19 ms (median). A full rebuild of the data takes about 90 s and 3.4 GB of memory at peak
on a laptop.

# 6. Engineering, edge cases and limitations

`make all` runs download, ingest, transformation, layer validation, experiment and report without
manual steps; with the committed response cache, a fresh clone with no API key reproduced the result
tables byte for byte on two machines (macOS; Windows with WSL2), in 23 and 22 minutes. The environment is locked with uv [32]; 623 tests with the
network blocked cover 98% of the package, 67 more test the web pages, and all run in CI [28–30]. The
contracts caught 29 of 29 row defects planted in a real month, and a month never loaded before
(December 2023, 570,394 flights) went through unchanged. Failures are typed: a changed or corrupt
download stops with no partial load; rate limits are retried and counted apart from wrong answers;
an interrupted run resumes from the cache; spend has a hard cap.

**Edge cases.** A partly loaded period ("winter 2024" lacks December 2023) is flagged beside the
answer; skipped years are not joined by a line; cancelled flights have no arrival delay and metrics
say how nulls count; a result of only nulls is reported as nothing found.

**Design trade-offs and challenges.** We chose deterministic retrieval over embeddings for
traceability and paid for it in recall. Strict scoring catches wrong numbers but also fails an answer
with one extra column. Hosted-model replies are made reproducible by caching, not by the model.
Building a test that the layer's author did not write was the hardest methodological problem.

**Limitations.** The test questions, the layer and the prompts all come from AI assistants working
from the same business definitions, which can flatter the layer setups. The draft review was done by
the assistant that wrote the curated layer. 75 questions cannot detect differences of a few points;
one dataset and two models of one vendor; one default reading per question. References were checked
to run, not read independently against the definitions; in the harder set 2 of 39 were wrong. The
ablation and the harder set use one model and one repeat. The correctness of chat replies is not
evaluated.

**Changes since the progress report.** 21.1 million rows from three years, not about 26 million;
the files share one column layout, so the mess is in codes, names, nulls and definitions. Questions
were written before the layers were tuned and frozen after (ten reworded to state the answer's
shape). The curated layer was rewritten, the draft also saw column notes, setup F was added, newer
models replaced Gemini 2.5, and the harder set came after the main results.

# 7. Ethical considerations

**Over-reliance on confident answers** is the main risk: a fluent number invites trust. Mitigations
built in: the reading, SQL and definitions used are shown; the model may refuse in the chat; missing
periods are flagged; invented figures are rejected. The figure check cannot catch a wrong conclusion,
so answers should support a decision, not make it. **Unfair comparison:** a denominator or a reused
code can move an airline down a ranking or give it another's record; definitions and rejected
alternatives are written down and change only by reviewed commit, and delay figures do not show
fault. **Data leaving the machine:** questions and chat results go to Google's API; the flight data
is public and holds no personal information, users should not type any, and deleting a chat removes
its stored replies and feedback.

# 8. Statement of contributions

**Naman Kumar Sahni** led the data and system side: ingesting and checking the BTS data (data
contracts, quarantine, cross-check, defect test), the star schema, the answering pipeline (model
client, cache, validator, executor), the command line, build and CI, and the chat application.
**Sheshang Ramesh** led the meaning and measurement side: the business definitions behind the
curated layer, the review of the drafted layer and its logged fixes, checking the test questions
and reference SQL, scoring and statistical analysis, the ablation, the harder question set, the
error analysis with its hand labels, and the reproduction on a second machine. Both designed the experiment and wrote the hypotheses, and each wrote the report
sections and slides for their own part.

**Use of AI tools.** An AI coding assistant (Claude Code, Anthropic) wrote most of the code and
documentation, drafted this report, and wrote the curated layer, the prompts, the development
questions and the review of the drafted layer, which the authors approved. A separate, isolated AI
agent wrote the test questions. The experiment's model was Google's Gemini.

# 9. References

::: {.refs}
[1] T. Yu et al., "Spider: A large-scale human-labeled dataset for complex and cross-domain semantic parsing and text-to-SQL task," *Proc. EMNLP*, 2018.

[2] J. Li et al., "Can LLM already serve as a database interface? (BIRD)," *Proc. NeurIPS*, 2023. arXiv:2305.03111.

[3] F. Lei et al., "Spider 2.0: Evaluating language models on real-world enterprise text-to-SQL workflows," *Proc. ICLR*, 2025. arXiv:2411.07763.

[4] P. Lewis et al., "Retrieval-augmented generation for knowledge-intensive NLP tasks," *Proc. NeurIPS*, 2020. arXiv:2005.11401.

[5] Q. McNemar, "Note on the sampling error of the difference between correlated proportions or percentages," *Psychometrika* 12, 1947.

[6] S. Holm, "A simple sequentially rejective multiple test procedure," *Scand. J. Statistics* 6(2), 1979.

[7] B. Efron, "Bootstrap methods: Another look at the jackknife," *Ann. Statistics* 7(1), 1979.

[8] dbt Labs, "dbt Semantic Layer." docs.getdbt.com/docs/use-dbt-semantic-layer/dbt-semantic-layer

[9] Cube, "Introduction." docs.cube.dev/introduction

[10] Google Cloud, "What is LookML?" docs.cloud.google.com/looker/docs/what-is-lookml

[11] Bureau of Transportation Statistics, "Reporting Carrier On-Time Performance." transtats.bts.gov

[12] daryaheyko, "Airline on-time statistics and delay causes (BTS)," Kaggle dataset.

[13] Google, "Gemini API models." ai.google.dev/gemini-api/docs/models

[14] DuckDB 2.0.1. M. Raasveldt and H. Mühleisen, *Proc. SIGMOD*, 2019.

[15] dbt-core 1.12.8. pypi.org/project/dbt-core

[16] dbt-duckdb 1.11.1. pypi.org/project/dbt-duckdb

[17] google-genai 3.7.0. pypi.org/project/google-genai

[18] Pydantic 2.14.4. pypi.org/project/pydantic

[19] PyYAML 6.0.4. pypi.org/project/PyYAML

[20] RapidFuzz 3.14.7. pypi.org/project/RapidFuzz

[21] SQLGlot 30.38.0. pypi.org/project/sqlglot

[22] Typer 0.29.3. pypi.org/project/typer

[23] NumPy 2.4.6. C. R. Harris et al., *Nature* 585, 2020.

[24] pandas 3.1.2. W. McKinney, *Proc. SciPy*, 2010.

[25] SciPy 1.17.1. P. Virtanen et al., *Nature Methods* 17, 2020.

[26] statsmodels 0.15.0. S. Seabold and J. Perktold, *Proc. SciPy*, 2010.

[27] Matplotlib 3.11.2. J. D. Hunter, *Comput. Sci. Eng.* 9(3), 2007.

[28] pytest 9.2.0. pypi.org/project/pytest

[29] pytest-cov 7.1.0. pypi.org/project/pytest-cov

[30] Ruff 0.17.6. pypi.org/project/ruff

[31] pre-commit 4.7.0. pypi.org/project/pre-commit

[32] uv. docs.astral.sh/uv

[33] GNU Make. gnu.org/software/make

[34] FastAPI 0.165.2. pypi.org/project/fastapi

[35] Uvicorn 0.55.0. pypi.org/project/uvicorn

[36] React and React DOM 19.3.1. npmjs.com/package/react

[37] Vite 8.4.1. npmjs.com/package/vite

[38] TypeScript 5.9.3. npmjs.com/package/typescript

[39] @vitejs/plugin-react 6.3.1. npmjs.com/package/@vitejs/plugin-react

[40] HTTPX 0.29.0. pypi.org/project/httpx
:::
