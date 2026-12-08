# Analysis plan

Written on 2026-12-05, after the development runs and before any run on test questions. The
hypotheses are those in the table below. The project authors approved this plan, including the
thresholds for H1 and H4, before the question file was tagged.

## Measures

- **Execution match** (primary): the predicted query returns the same number of rows and columns as
  the reference query with the same values. Counts must be equal; other numbers may differ by at
  most 0.005, which forgives a missing two-decimal rounding and nothing more. Column names and
  column order do not matter; row order matters only where the question asks for an order.
- **Exact match** (for H5): the same query text after normalising formatting and keyword case.
- An answer that fails to parse or run counts as wrong. A model call that never got a reply counts
  as an infrastructure failure: it is reported and left out of the accuracy.

## Unit and uncertainty

The unit is the question. The three repeats of a question are averaged first. Intervals are 95%
percentile bootstrap intervals that resample questions (10,000 samples, fixed seed). Each model is
analysed separately.

## Planned comparisons

| Hypothesis | Comparison | Supported if |
| --- | --- | --- |
| H1: C beats A by a wide margin | C - A | difference at least 20 points and Holm p < 0.05 |
| H2: E lies between A and C | E - A, C - E | both differences positive |
| H3: F lies between E and C | F - E, C - F | both differences positive |
| H4: D-raw lies between B and C; D-reviewed is close to C | D-raw - B, C - D-raw, C - D-reviewed | first two positive; C - D-reviewed within 5 points |
| H5: exact match is far below execution match | per setup | exact match at least 30 points lower |
| H6: ambiguity, code reuse and geography are hardest | per category | these three have the lowest accuracy averaged over setups |

For H2 to H4 the direction is read from the point estimate, and the interval says how far it can be
trusted. Paired tests use exact McNemar on the verdict per question (right in more than half of the
repeats), with Holm correction over the eight comparisons within one model. With 75 questions,
differences of a few points will not be detectable.

## Limitations known in advance

- The curated layer, the prompts and the development questions have one author. The test questions
  were written by a separate agent from the database schema and the business rules, without access
  to the layer or the prompts.
- The review of the AI-drafted layer was done by the same assistant that wrote the curated layer.
- Development accuracy of C, D-reviewed and F is at the ceiling, so development questions can no
  longer separate them.
- Scoring requires the exact output shape, so an answer with an extra column is wrong.
- The business rules do not define every measure a user might ask for, for example departure-side
  rates, or whether territories belong in regional breakdowns.
- Raw-file checksums were pinned at first download.
