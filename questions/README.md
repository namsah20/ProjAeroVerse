# Question files

| File | Contents | Used for |
| --- | --- | --- |
| `test.yaml` | 75 questions, frozen at git tag `test-freeze` | The published results |
| `dev.yaml` | 20 questions | Tuning the prompts and retriever; setup E's examples |
| `starter.yaml` | 20 template questions, flagged `starter: true` | Examples of the format; checking the harness |

## Format

Each file holds one list, `questions`.

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | `D001` (development), `T001` (test) or `S001` (starter), unique in the file |
| `text` or `question` | yes | The question as the model sees it, unique in the file |
| `type` or `category` | yes | `simple`, `ranking`, `time`, `ambiguity`, `ambiguous_metric`, `code_reuse`, `geography`, `unanswerable` |
| `reference_sql` | unless refused | One DuckDB `SELECT` over the mart tables that gives the primary answer |
| `valid_readings` | no | Other right answers: a list of `{sql, reason}` |
| `should_refuse` | no | `true` when the data cannot answer; then there is no SQL |
| `ambiguity` | no | `none`, `metric`, `time`, `entity` or `geography` |
| `ordered` | no | `true` when the order of the rows is part of the answer |
| `reading` | no | How the question is meant, in words |
| `starter` | no | `true` for template questions |

A question should say what shape its answer has ("give the airport code and the count, busiest
first"), because results are compared by value.

- **Execution match** accepts the primary reference or any valid reading. **Strict match** accepts
  only the primary one. Column names and column order are ignored, and row order too unless
  `ordered` is set. Counts must be equal; other numbers may differ by half of the second decimal.
- A question with `should_refuse` is right only if the model refuses. Models can refuse only in runs
  with `answering.refusal` switched on.

Check a file before using it. Every query must run and return rows, and the command prints the hash
that is stored with each result:

```sh
uv run aeroverse check-questions --file questions/dev.yaml --verbose
```

## Files beside a frozen set

A frozen question file is not edited to add information about it. Two files sit beside `test.yaml`:

- `test_annotations.yaml`: an ambiguity tag for every question, with the rule used. It records the
  hash of the question file and that the tags were **added after the results had been seen**.
- `test_failure_labels.csv`: queries that the labelling rules could not explain. Put a label in
  `manual_label` and rerun `make report`.

## Independence rule

Reference SQL must not be written by whoever writes the semantic layer: a shared mistake would
otherwise cancel out and look correct. Nothing is tuned on test questions, and a frozen file is
never edited. A change goes into a new file with a new freeze tag and a new run.

How the current files were written:

- `test.yaml`: by an AI agent isolated from the layer, working from the database schema and
  [the business definitions](../docs/business_rules.md). The authors spot-checked the questions. Its
  author reworded ten of them before the freeze to state the shape of the answer.
- `dev.yaml` and `starter.yaml`: by the AI assistant that also wrote the curated layer. They are not
  independent of it and no published accuracy rests on them.

The test set has no other valid readings and no questions to be refused.
