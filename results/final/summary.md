# Results: final

- Answers: 3150 of 3150 planned; infrastructure failures: 0
- Code: commit ef133f4
- Questions: sha256 8cb1a350c5e7; data: e2111bc9b098
- Cost of these answers: $5.0404

## Accuracy

Percent of questions, repeats averaged. Interval: 95% bootstrap over questions. Stable: questions whose repeats all agree. Valid: answers whose query passed the checks and ran.

| Model | Setup | Questions | Execution | Low | High | Exact match | Stable | Valid | Bad SQL | Malformed | Retried | Infra |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 75 | 64.9 | 54.2 | 75.1 | 0.0 | 94.7 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | B | 75 | 66.2 | 55.6 | 76.4 | 0.0 | 93.3 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | C | 75 | 92.9 | 86.7 | 98.2 | 0.0 | 98.7 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-raw | 75 | 72.0 | 61.8 | 81.8 | 0.0 | 94.7 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-reviewed | 75 | 91.6 | 84.9 | 96.9 | 0.0 | 97.3 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | E | 75 | 90.2 | 83.6 | 96.0 | 0.0 | 92.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | F | 75 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.5-flash-lite | A | 75 | 63.1 | 52.4 | 73.3 | 0.0 | 93.3 | 100.0 | 0.0 | 0.0 | 1.8 | 0 |
| gemini-3.5-flash-lite | B | 75 | 64.4 | 53.8 | 74.2 | 0.0 | 88.0 | 100.0 | 0.0 | 0.0 | 0.4 | 0 |
| gemini-3.5-flash-lite | C | 75 | 92.0 | 85.3 | 97.3 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 2.7 | 0 |
| gemini-3.5-flash-lite | D-raw | 75 | 64.4 | 53.8 | 74.7 | 0.0 | 89.3 | 100.0 | 0.0 | 0.0 | 0.9 | 0 |
| gemini-3.5-flash-lite | D-reviewed | 75 | 86.7 | 78.7 | 93.3 | 0.0 | 93.3 | 100.0 | 0.0 | 0.0 | 0.9 | 0 |
| gemini-3.5-flash-lite | E | 75 | 87.1 | 79.6 | 93.3 | 0.0 | 90.7 | 100.0 | 0.0 | 0.0 | 1.8 | 0 |
| gemini-3.5-flash-lite | F | 75 | 92.9 | 87.1 | 97.3 | 0.0 | 93.3 | 100.0 | 0.0 | 0.0 | 2.7 | 0 |

## Planned comparisons

Difference in percentage points, paired by question. p: exact McNemar on the majority verdict per question; Holm correction within each model.

| Model | Hypothesis | Comparison | Questions | Difference | Low | High | Only first right | Only second right | p | p (Holm) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | H1 | C - A | 75 | +28.0 | +18.2 | +38.2 | 22 | 0 | <0.001 | <0.001 |
| gemini-3.8-flash | H2 | E - A | 75 | +25.3 | +16.0 | +35.6 | 20 | 1 | <0.001 | <0.001 |
| gemini-3.8-flash | H2 | C - E | 75 | +2.7 | -0.4 | +6.7 | 3 | 0 | 0.250 | 0.500 |
| gemini-3.8-flash | H3 | F - E | 75 | +9.8 | +4.0 | +16.4 | 8 | 0 | 0.008 | 0.039 |
| gemini-3.8-flash | H3 | C - F | 75 | -7.1 | -13.3 | -1.8 | 0 | 5 | 0.062 | 0.250 |
| gemini-3.8-flash | H4 | D-raw - B | 75 | +5.8 | +0.4 | +12.0 | 7 | 1 | 0.070 | 0.250 |
| gemini-3.8-flash | H4 | C - D-raw | 75 | +20.9 | +12.0 | +30.2 | 16 | 0 | <0.001 | <0.001 |
| gemini-3.8-flash | H4 | C - D-reviewed | 75 | +1.3 | -1.3 | +4.9 | 2 | 0 | 0.500 | 0.500 |
| gemini-3.5-flash-lite | H1 | C - A | 75 | +28.9 | +18.2 | +40.0 | 24 | 2 | <0.001 | <0.001 |
| gemini-3.5-flash-lite | H2 | E - A | 75 | +24.0 | +13.8 | +34.7 | 21 | 1 | <0.001 | <0.001 |
| gemini-3.5-flash-lite | H2 | C - E | 75 | +4.9 | -2.2 | +12.4 | 5 | 3 | 0.727 | 1.000 |
| gemini-3.5-flash-lite | H3 | F - E | 75 | +5.8 | +0.9 | +11.6 | 4 | 1 | 0.375 | 1.000 |
| gemini-3.5-flash-lite | H3 | C - F | 75 | -0.9 | -5.8 | +4.0 | 2 | 3 | 1.000 | 1.000 |
| gemini-3.5-flash-lite | H4 | D-raw - B | 75 | +0.0 | -5.8 | +5.8 | 5 | 4 | 1.000 | 1.000 |
| gemini-3.5-flash-lite | H4 | C - D-raw | 75 | +27.6 | +17.3 | +38.2 | 21 | 1 | <0.001 | <0.001 |
| gemini-3.5-flash-lite | H4 | C - D-reviewed | 75 | +5.3 | -0.4 | +11.6 | 4 | 1 | 0.375 | 1.000 |

## By question category

| Model | Setup | simple (15) | ambiguity (15) | time (15) | code reuse (15) | geography (15) |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 100.0 | 66.7 | 68.9 | 46.7 | 42.2 |
| gemini-3.8-flash | B | 100.0 | 64.4 | 57.8 | 55.6 | 53.3 |
| gemini-3.8-flash | C | 100.0 | 91.1 | 100.0 | 100.0 | 73.3 |
| gemini-3.8-flash | D-raw | 100.0 | 77.8 | 73.3 | 60.0 | 48.9 |
| gemini-3.8-flash | D-reviewed | 100.0 | 93.3 | 93.3 | 100.0 | 71.1 |
| gemini-3.8-flash | E | 100.0 | 95.6 | 100.0 | 84.4 | 71.1 |
| gemini-3.8-flash | F | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| gemini-3.5-flash-lite | A | 100.0 | 64.4 | 57.8 | 46.7 | 46.7 |
| gemini-3.5-flash-lite | B | 100.0 | 51.1 | 62.2 | 46.7 | 62.2 |
| gemini-3.5-flash-lite | C | 100.0 | 93.3 | 100.0 | 100.0 | 66.7 |
| gemini-3.5-flash-lite | D-raw | 100.0 | 68.9 | 62.2 | 48.9 | 42.2 |
| gemini-3.5-flash-lite | D-reviewed | 100.0 | 93.3 | 95.6 | 82.2 | 62.2 |
| gemini-3.5-flash-lite | E | 100.0 | 91.1 | 97.8 | 82.2 | 64.4 |
| gemini-3.5-flash-lite | F | 100.0 | 100.0 | 100.0 | 97.8 | 66.7 |

## By type of ambiguity

Percent of questions, repeats averaged; the number of questions is in brackets. The tags were added after the results had been seen, so this breakdown is exploratory.

| Model | Setup | none (17) | metric (18) | time (10) | entity (15) | geography (15) |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 100.0 | 68.5 | 60.0 | 46.7 | 42.2 |
| gemini-3.8-flash | B | 100.0 | 66.7 | 43.3 | 55.6 | 53.3 |
| gemini-3.8-flash | C | 100.0 | 92.6 | 100.0 | 100.0 | 73.3 |
| gemini-3.8-flash | D-raw | 100.0 | 75.9 | 70.0 | 60.0 | 48.9 |
| gemini-3.8-flash | D-reviewed | 100.0 | 88.9 | 100.0 | 100.0 | 71.1 |
| gemini-3.8-flash | E | 100.0 | 96.3 | 100.0 | 84.4 | 71.1 |
| gemini-3.8-flash | F | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| gemini-3.5-flash-lite | A | 100.0 | 68.5 | 40.0 | 46.7 | 46.7 |
| gemini-3.5-flash-lite | B | 100.0 | 57.4 | 46.7 | 46.7 | 62.2 |
| gemini-3.5-flash-lite | C | 100.0 | 94.4 | 100.0 | 100.0 | 66.7 |
| gemini-3.5-flash-lite | D-raw | 100.0 | 72.2 | 46.7 | 48.9 | 42.2 |
| gemini-3.5-flash-lite | D-reviewed | 100.0 | 92.6 | 96.7 | 82.2 | 62.2 |
| gemini-3.5-flash-lite | E | 100.0 | 92.6 | 96.7 | 82.2 | 64.4 |
| gemini-3.5-flash-lite | F | 100.0 | 100.0 | 100.0 | 97.8 | 66.7 |

## Wrong answers

Number of wrong answers, every repeat counted. Labels come from rules comparing what the generated and the reference query select, so treat them as heuristic. Where several apply, the first of time window, join, entity and denominator counts. Labelled by hand: 0. Still needing a label: 24. Every answer is listed in failures.csv.

| Model | Setup | Wrong | wrong time window | wrong join | wrong entity | wrong denominator | needs manual label |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 79 | 12 | 1 | 41 | 21 | 4 |
| gemini-3.8-flash | B | 76 | 12 | 0 | 37 | 25 | 2 |
| gemini-3.8-flash | C | 16 | 0 | 3 | 12 | 0 | 1 |
| gemini-3.8-flash | D-raw | 63 | 9 | 0 | 41 | 12 | 1 |
| gemini-3.8-flash | D-reviewed | 19 | 0 | 0 | 13 | 6 | 0 |
| gemini-3.8-flash | E | 22 | 0 | 2 | 20 | 0 | 0 |
| gemini-3.5-flash-lite | A | 83 | 12 | 0 | 39 | 29 | 3 |
| gemini-3.5-flash-lite | B | 80 | 10 | 0 | 32 | 33 | 5 |
| gemini-3.5-flash-lite | C | 18 | 0 | 0 | 15 | 0 | 3 |
| gemini-3.5-flash-lite | D-raw | 80 | 11 | 1 | 42 | 26 | 0 |
| gemini-3.5-flash-lite | D-reviewed | 30 | 1 | 0 | 25 | 4 | 0 |
| gemini-3.5-flash-lite | E | 29 | 0 | 0 | 23 | 1 | 5 |
| gemini-3.5-flash-lite | F | 16 | 0 | 0 | 16 | 0 | 0 |

## Why exact and execution match disagree

Over the answers that returned the right rows, in percent. The first table brings the generated and the reference text closer step by step: formatting, then output and table names, then the order of conditions and joins.

| Model | Setup | Right answers | Same text | Same but for names | Same but for order too |
| --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 146 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | B | 149 | 0.0 | 0.7 | 0.7 |
| gemini-3.8-flash | C | 209 | 0.0 | 0.0 | 1.4 |
| gemini-3.8-flash | D-raw | 162 | 0.0 | 0.0 | 0.0 |
| gemini-3.8-flash | D-reviewed | 206 | 0.0 | 0.0 | 0.5 |
| gemini-3.8-flash | E | 203 | 0.0 | 5.4 | 6.9 |
| gemini-3.8-flash | F | 225 | 0.0 | 0.4 | 2.2 |
| gemini-3.5-flash-lite | A | 142 | 0.0 | 0.0 | 0.0 |
| gemini-3.5-flash-lite | B | 145 | 0.0 | 0.0 | 0.0 |
| gemini-3.5-flash-lite | C | 207 | 0.0 | 0.0 | 1.4 |
| gemini-3.5-flash-lite | D-raw | 145 | 0.0 | 0.0 | 0.0 |
| gemini-3.5-flash-lite | D-reviewed | 195 | 0.0 | 0.0 | 0.0 |
| gemini-3.5-flash-lite | E | 196 | 0.0 | 1.5 | 1.5 |
| gemini-3.5-flash-lite | F | 209 | 0.0 | 0.0 | 1.4 |

Share of the same answers whose query still differs from the reference in each way. One answer may differ in several. Column definitions are in `evalx/agreement.py`.

| Model | Setup | Right answers | other tables | other select | other filters | other grouping | other ordering | other shape | calendar join | count form | pattern match |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 146 | 87.7 | 44.5 | 95.9 | 17.1 | 17.1 | 11.0 | 87.7 | 14.4 | 11.0 |
| gemini-3.8-flash | B | 149 | 73.8 | 40.9 | 96.6 | 16.8 | 17.4 | 13.4 | 73.8 | 12.8 | 14.1 |
| gemini-3.8-flash | C | 209 | 77.0 | 78.9 | 87.6 | 9.1 | 24.4 | 12.4 | 77.0 | 69.9 | 12.4 |
| gemini-3.8-flash | D-raw | 162 | 85.2 | 84.6 | 95.1 | 17.9 | 26.5 | 14.8 | 85.2 | 66.7 | 12.3 |
| gemini-3.8-flash | D-reviewed | 206 | 69.4 | 82.5 | 94.2 | 15.0 | 24.3 | 13.1 | 69.4 | 68.9 | 13.6 |
| gemini-3.8-flash | E | 203 | 80.3 | 41.9 | 88.2 | 16.7 | 15.8 | 15.8 | 80.3 | 2.0 | 10.3 |
| gemini-3.8-flash | F | 225 | 77.3 | 80.0 | 86.2 | 7.1 | 25.8 | 9.8 | 77.3 | 72.4 | 18.7 |
| gemini-3.5-flash-lite | A | 142 | 92.3 | 46.5 | 96.5 | 14.8 | 13.4 | 14.1 | 92.3 | 9.2 | 10.6 |
| gemini-3.5-flash-lite | B | 145 | 90.3 | 49.0 | 96.6 | 15.2 | 18.6 | 13.1 | 90.3 | 13.8 | 13.8 |
| gemini-3.5-flash-lite | C | 207 | 77.3 | 84.1 | 89.9 | 11.1 | 25.6 | 17.4 | 76.8 | 71.0 | 7.2 |
| gemini-3.5-flash-lite | D-raw | 145 | 86.2 | 86.9 | 96.6 | 13.8 | 24.8 | 15.2 | 86.2 | 59.3 | 8.3 |
| gemini-3.5-flash-lite | D-reviewed | 195 | 83.6 | 83.6 | 95.9 | 15.9 | 25.6 | 18.5 | 83.6 | 66.2 | 11.3 |
| gemini-3.5-flash-lite | E | 196 | 85.7 | 46.9 | 89.3 | 15.8 | 13.3 | 16.8 | 85.7 | 2.0 | 9.2 |
| gemini-3.5-flash-lite | F | 209 | 78.5 | 80.4 | 89.5 | 11.5 | 23.0 | 15.3 | 78.5 | 71.8 | 12.0 |

## Retrieval

How well the retriever picked the dimensions that stand for one column. A question needs one when its reference query reads that column; metrics and business rules are not scored. Recall, precision and 'all retrieved' are in percent, averaged over questions. The last four columns split execution accuracy by whether any needed dimension was missed. Descriptive; added after the results had been seen, and not used for tuning.

| Model | Setup | Questions needing one | Recall | Precision | All retrieved | n | Accuracy when all retrieved | n missed | Accuracy when one missed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | C | 49 | 65.3 | 76.2 | 63.3 | 31 | 96.8 | 18 | 75.9 |
| gemini-3.8-flash | D-raw | 56 | 35.7 | 57.1 | 28.6 | 16 | 81.2 | 40 | 57.5 |
| gemini-3.8-flash | D-reviewed | 56 | 35.7 | 57.1 | 28.6 | 16 | 100.0 | 40 | 84.2 |
| gemini-3.5-flash-lite | C | 49 | 65.3 | 76.2 | 63.3 | 31 | 93.5 | 18 | 77.8 |
| gemini-3.5-flash-lite | D-raw | 56 | 35.7 | 57.1 | 28.6 | 16 | 75.0 | 40 | 50.8 |
| gemini-3.5-flash-lite | D-reviewed | 56 | 35.7 | 57.1 | 28.6 | 16 | 100.0 | 40 | 75.8 |

## Tokens and cost per answer

| Model | Setup | Input | Output | Thinking | USD per answer | USD total |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 526 | 372 | 230 | 0.00179 | 0.403 |
| gemini-3.8-flash | B | 1133 | 568 | 413 | 0.00298 | 0.671 |
| gemini-3.8-flash | C | 1354 | 210 | 49 | 0.00180 | 0.405 |
| gemini-3.8-flash | D-raw | 1486 | 275 | 118 | 0.00215 | 0.483 |
| gemini-3.8-flash | D-reviewed | 1562 | 215 | 58 | 0.00198 | 0.445 |
| gemini-3.8-flash | E | 2594 | 147 | 6 | 0.00250 | 0.562 |
| gemini-3.8-flash | F | 3072 | 161 | 4 | 0.00291 | 0.655 |
| gemini-3.5-flash-lite | A | 538 | 144 | 0 | 0.00052 | 0.117 |
| gemini-3.5-flash-lite | B | 1106 | 155 | 0 | 0.00072 | 0.162 |
| gemini-3.5-flash-lite | C | 1395 | 171 | 0 | 0.00085 | 0.190 |
| gemini-3.5-flash-lite | D-raw | 1485 | 162 | 0 | 0.00085 | 0.191 |
| gemini-3.5-flash-lite | D-reviewed | 1578 | 164 | 0 | 0.00088 | 0.199 |
| gemini-3.5-flash-lite | E | 2644 | 135 | 0 | 0.00113 | 0.254 |
| gemini-3.5-flash-lite | F | 3174 | 159 | 0 | 0.00135 | 0.303 |

## Figures

![accuracy](accuracy.png)
![categories](categories.png)
![comparisons](comparisons.png)
![ambiguity](ambiguity.png)
