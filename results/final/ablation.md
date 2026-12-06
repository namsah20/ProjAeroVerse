# Ablation of the curated layer

Setup C answered the frozen test questions with gemini-3.8-flash, once per variant. Each variant is the curated layer without one part. The comparison is with the first repeat of the published run of setup C on the same questions. Differences are in percentage points; the interval is a bootstrap over questions; p is an exact McNemar test, Holm-corrected over the variants.

| Variant | Removes | Questions | Execution match % | Difference (points) | CI low | CI high | Right only with the part | Right only without it | p (Holm) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| full | nothing | 75 | 93.3 | - | - | - | - | - | - |
| no_rules | the business rules (airline identity, code reuse, formats) | 75 | 80.0 | -13.3 | -22.7 | -5.3 | 11 | 1 | 0.025 |
| no_joins | the legal join paths | 75 | 93.3 | +0.0 | -0.0 | -0.0 | 0 | 0 | 1.000 |
| no_dimensions | the dimensions (periods, places, regions) | 75 | 93.3 | +0.0 | -0.0 | -0.0 | 0 | 0 | 1.000 |
| no_synonyms | every synonym, so the retriever matches names and text only | 75 | 74.7 | -18.7 | -28.0 | -10.7 | 14 | 0 | <0.001 |
| no_readings | the denominator, null handling and other readings of each metric | 75 | 93.3 | +0.0 | -0.0 | -0.0 | 0 | 0 | 1.000 |

## By question category (execution match %)

| Category | full | no_rules | no_joins | no_dimensions | no_synonyms | no_readings |
| --- | --- | --- | --- | --- | --- | --- |
| ambiguity | 93.3 | 100.0 | 93.3 | 93.3 | 93.3 | 93.3 |
| code_reuse | 100.0 | 66.7 | 100.0 | 100.0 | 66.7 | 100.0 |
| geography | 73.3 | 60.0 | 73.3 | 73.3 | 46.7 | 73.3 |
| simple | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| time | 100.0 | 73.3 | 100.0 | 100.0 | 66.7 | 100.0 |
