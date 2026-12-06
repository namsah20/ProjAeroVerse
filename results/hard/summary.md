# Results: hard

- Answers: 273 of 273 planned; infrastructure failures: 0
- Code: commit 3004ce4
- Questions: sha256 5ebffb1b9266; data: e2111bc9b098
- Cost of these answers: $0.6034

## Accuracy

Percent of questions, repeats averaged. Interval: 95% bootstrap over questions. Stable: questions whose repeats all agree. Valid: answers whose query passed the checks and ran.

| Model | Setup | Questions | Execution | Low | High | Strict execution | Refusal accuracy | Exact match | Stable | Valid | Bad SQL | Malformed | Retried | Infra |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 39 | 53.8 | 38.5 | 69.2 | 51.3 | 97.4 | 0.0 | 100.0 | 89.7 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | B | 39 | 53.8 | 38.5 | 69.2 | 53.8 | 97.4 | 0.0 | 100.0 | 89.7 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | C | 39 | 84.6 | 71.8 | 94.9 | 84.6 | 97.4 | 0.0 | 100.0 | 89.7 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-raw | 39 | 51.3 | 35.9 | 66.7 | 51.3 | 97.4 | 0.0 | 100.0 | 89.7 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-reviewed | 39 | 87.2 | 76.9 | 97.4 | 84.6 | 97.4 | 0.0 | 100.0 | 89.7 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | E | 39 | 84.6 | 71.8 | 94.9 | 82.1 | 100.0 | 2.6 | 100.0 | 87.2 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | F | 39 | 89.7 | 79.5 | 97.4 | 89.7 | 100.0 | 0.0 | 100.0 | 87.2 | 0.0 | 0.0 | 0.0 | 0 |

## Planned comparisons

Difference in percentage points, paired by question. p: exact McNemar on the majority verdict per question; Holm correction within each model.

| Model | Hypothesis | Comparison | Questions | Difference | Low | High | Only first right | Only second right | p | p (Holm) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | H1 | C - A | 39 | +30.8 | +12.8 | +48.7 | 14 | 2 | 0.004 | 0.025 |
| gemini-3.8-flash | H2 | E - A | 39 | +30.8 | +15.4 | +46.2 | 13 | 1 | 0.002 | 0.013 |
| gemini-3.8-flash | H2 | C - E | 39 | +0.0 | -12.8 | +12.8 | 3 | 3 | 1.000 | 1.000 |
| gemini-3.8-flash | H3 | F - E | 39 | +5.1 | -5.1 | +15.4 | 3 | 1 | 0.625 | 1.000 |
| gemini-3.8-flash | H3 | C - F | 39 | -5.1 | -12.8 | +0.0 | 0 | 2 | 0.500 | 1.000 |
| gemini-3.8-flash | H4 | D-raw - B | 39 | -2.6 | -10.3 | +5.1 | 1 | 2 | 1.000 | 1.000 |
| gemini-3.8-flash | H4 | C - D-raw | 39 | +33.3 | +17.9 | +51.3 | 14 | 1 | <0.001 | 0.008 |
| gemini-3.8-flash | H4 | C - D-reviewed | 39 | -2.6 | -12.8 | +5.1 | 1 | 2 | 1.000 | 1.000 |

## By question category

| Model | Setup | ranking (8) | ambiguity (5) | time (8) | code reuse (6) | geography (7) | unanswerable (5) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 50.0 | 40.0 | 37.5 | 100.0 | 28.6 | 80.0 |
| gemini-3.8-flash | B | 62.5 | 20.0 | 37.5 | 100.0 | 28.6 | 80.0 |
| gemini-3.8-flash | C | 87.5 | 80.0 | 75.0 | 100.0 | 85.7 | 80.0 |
| gemini-3.8-flash | D-raw | 37.5 | 20.0 | 50.0 | 100.0 | 28.6 | 80.0 |
| gemini-3.8-flash | D-reviewed | 87.5 | 80.0 | 87.5 | 100.0 | 85.7 | 80.0 |
| gemini-3.8-flash | E | 100.0 | 80.0 | 75.0 | 83.3 | 71.4 | 100.0 |
| gemini-3.8-flash | F | 100.0 | 80.0 | 75.0 | 100.0 | 85.7 | 100.0 |

## By type of ambiguity

Percent of questions, repeats averaged; the number of questions is in brackets.

| Model | Setup | none (34) | metric (2) | entity (1) | geography (2) |
| --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 55.9 | 100.0 | 0.0 | 0.0 |
| gemini-3.8-flash | B | 58.8 | 50.0 | 0.0 | 0.0 |
| gemini-3.8-flash | C | 85.3 | 100.0 | 0.0 | 100.0 |
| gemini-3.8-flash | D-raw | 55.9 | 50.0 | 0.0 | 0.0 |
| gemini-3.8-flash | D-reviewed | 88.2 | 100.0 | 0.0 | 100.0 |
| gemini-3.8-flash | E | 85.3 | 100.0 | 0.0 | 100.0 |
| gemini-3.8-flash | F | 91.2 | 100.0 | 0.0 | 100.0 |

## Wrong answers

Number of wrong answers, every repeat counted. Labels come from rules comparing what the generated and the reference query select, so treat them as heuristic. Where several apply, the first of time window, join, entity and denominator counts. Labelled by hand: 0. Still needing a label: 16. Every answer is listed in failures.csv.

| Model | Setup | Wrong | missed refusal | wrong time window | wrong entity | wrong denominator | needs manual label |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 18 | 1 | 1 | 6 | 8 | 2 |
| gemini-3.8-flash | B | 18 | 1 | 2 | 7 | 7 | 1 |
| gemini-3.8-flash | C | 6 | 1 | 1 | 2 | 0 | 2 |
| gemini-3.8-flash | D-raw | 19 | 1 | 1 | 6 | 7 | 4 |
| gemini-3.8-flash | D-reviewed | 5 | 1 | 1 | 1 | 0 | 2 |
| gemini-3.8-flash | E | 6 | 0 | 1 | 3 | 0 | 2 |
| gemini-3.8-flash | F | 4 | 0 | 1 | 0 | 0 | 3 |

## Why exact and execution match disagree

Over the answers that returned the right rows, in percent. The first table brings the generated and the reference text closer step by step: formatting, then output and table names, then the order of conditions and joins.

| Model | Setup | Right answers | Same text | Same but for names | Same but for order too |
| --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 17 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | B | 17 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | C | 29 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | D-raw | 16 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | D-reviewed | 30 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | E | 28 | 3.6 | 3.6 | 3.6 |
| gemini-3.8-flash | F | 30 | 0.0 | 0.0 | 0.0 |

Share of the same answers whose query still differs from the reference in each way. One answer may differ in several. Column definitions are in `evalx/agreement.py`.

| Model | Setup | Right answers | other tables | other select | other filters | other grouping | other ordering | other shape | calendar join | count form | pattern match |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 17 | 64.7 | 52.9 | 88.2 | 11.8 | 47.1 | 5.9 | 64.7 | 17.6 | 0.0 |
| gemini-3.8-flash | B | 17 | 47.1 | 52.9 | 88.2 | 17.6 | 58.8 | 11.8 | 47.1 | 17.6 | 0.0 |
| gemini-3.8-flash | C | 29 | 82.8 | 82.8 | 89.7 | 24.1 | 55.2 | 17.2 | 82.8 | 72.4 | 6.9 |
| gemini-3.8-flash | D-raw | 16 | 56.2 | 50.0 | 87.5 | 12.5 | 50.0 | 0.0 | 56.2 | 31.2 | 6.2 |
| gemini-3.8-flash | D-reviewed | 30 | 50.0 | 66.7 | 86.7 | 10.0 | 53.3 | 6.7 | 50.0 | 36.7 | 13.3 |
| gemini-3.8-flash | E | 28 | 85.7 | 60.7 | 89.3 | 3.6 | 53.6 | 10.7 | 85.7 | 3.6 | 14.3 |
| gemini-3.8-flash | F | 30 | 83.3 | 86.7 | 90.0 | 26.7 | 60.0 | 13.3 | 83.3 | 76.7 | 6.7 |

## Retrieval

How well the retriever picked the dimensions that stand for one column. A question needs one when its reference query reads that column; metrics and business rules are not scored. Recall, precision and 'all retrieved' are in percent, averaged over questions. The last four columns split execution accuracy by whether any needed dimension was missed. Descriptive; added after the results had been seen, and not used for tuning.

| Model | Setup | Questions needing one | Recall | Precision | All retrieved | n | Accuracy when all retrieved | n missed | Accuracy when one missed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | C | 27 | 75.9 | 88.2 | 70.4 | 19 | 84.2 | 8 | 87.5 |
| gemini-3.8-flash | D-raw | 33 | 48.0 | 77.3 | 39.4 | 13 | 53.8 | 20 | 40.0 |
| gemini-3.8-flash | D-reviewed | 33 | 48.0 | 77.3 | 39.4 | 13 | 100.0 | 20 | 80.0 |

## Tokens and cost per answer

| Model | Setup | Input | Output | Thinking | USD per answer | USD total |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 613 | 259 | 90 | 0.00143 | 0.056 |
| gemini-3.8-flash | B | 1187 | 335 | 164 | 0.00215 | 0.084 |
| gemini-3.8-flash | C | 1522 | 204 | 7 | 0.00191 | 0.074 |
| gemini-3.8-flash | D-raw | 1596 | 177 | 0 | 0.00186 | 0.073 |
| gemini-3.8-flash | D-reviewed | 1722 | 202 | 19 | 0.00205 | 0.080 |
| gemini-3.8-flash | E | 2681 | 258 | 80 | 0.00298 | 0.116 |
| gemini-3.8-flash | F | 3159 | 194 | 0 | 0.00310 | 0.121 |

## Figures

![accuracy](accuracy.png)
![categories](categories.png)
![comparisons](comparisons.png)
![ambiguity](ambiguity.png)
