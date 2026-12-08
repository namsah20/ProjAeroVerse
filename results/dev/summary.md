# Results: dev

- Answers: 140 of 140 planned; infrastructure failures: 0
- Code: commit ef133f4
- Questions: sha256 48e8f27fa5f7; data: e2111bc9b098
- Cost of these answers: $0.3316

## Accuracy

Percent of questions, repeats averaged. Interval: 95% bootstrap over questions. Stable: questions whose repeats all agree. Valid: answers whose query passed the checks and ran.

| Model | Setup | Questions | Execution | Low | High | Exact match | Stable | Valid | Bad SQL | Malformed | Retried | Infra |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 20 | 65.0 | 45.0 | 85.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | B | 20 | 60.0 | 40.0 | 80.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | C | 20 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-raw | 20 | 70.0 | 50.0 | 90.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | D-reviewed | 20 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | E | 20 | 80.0 | 60.0 | 95.0 | 20.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |
| gemini-3.8-flash | F | 20 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 0.0 | 0.0 | 0.0 | 0 |

## Planned comparisons

Difference in percentage points, paired by question. p: exact McNemar on the majority verdict per question; Holm correction within each model.

| Model | Hypothesis | Comparison | Questions | Difference | Low | High | Only first right | Only second right | p | p (Holm) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | H1 | C - A | 20 | +35.0 | +15.0 | +55.0 | 7 | 0 | 0.016 | 0.125 |
| gemini-3.8-flash | H2 | E - A | 20 | +15.0 | -5.0 | +35.0 | 4 | 1 | 0.375 | 1.000 |
| gemini-3.8-flash | H2 | C - E | 20 | +20.0 | +5.0 | +40.0 | 4 | 0 | 0.125 | 0.750 |
| gemini-3.8-flash | H3 | F - E | 20 | +20.0 | +5.0 | +40.0 | 4 | 0 | 0.125 | 0.750 |
| gemini-3.8-flash | H3 | C - F | 20 | +0.0 | +0.0 | +0.0 | 0 | 0 | 1.000 | 1.000 |
| gemini-3.8-flash | H4 | D-raw - B | 20 | +10.0 | +0.0 | +25.0 | 2 | 0 | 0.500 | 1.000 |
| gemini-3.8-flash | H4 | C - D-raw | 20 | +30.0 | +10.0 | +50.0 | 6 | 0 | 0.031 | 0.219 |
| gemini-3.8-flash | H4 | C - D-reviewed | 20 | +0.0 | +0.0 | +0.0 | 0 | 0 | 1.000 | 1.000 |

## By question category

| Model | Setup | simple (4) | ambiguity (4) | time (4) | code reuse (4) | geography (4) |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 100.0 | 50.0 | 75.0 | 75.0 | 25.0 |
| gemini-3.8-flash | B | 100.0 | 50.0 | 50.0 | 75.0 | 25.0 |
| gemini-3.8-flash | C | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| gemini-3.8-flash | D-raw | 100.0 | 50.0 | 75.0 | 75.0 | 50.0 |
| gemini-3.8-flash | D-reviewed | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| gemini-3.8-flash | E | 100.0 | 100.0 | 75.0 | 50.0 | 75.0 |
| gemini-3.8-flash | F | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |

## Wrong answers

Number of wrong answers, every repeat counted. Labels come from rules comparing what the generated and the reference query select, so treat them as heuristic. Where several apply, the first of time window, join, entity and denominator counts. Labelled by hand: 0. Still needing a label: 0. Every answer is listed in failures.csv.

| Model | Setup | Wrong | wrong time window | wrong entity | wrong denominator |
| --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 7 | 1 | 2 | 4 |
| gemini-3.8-flash | B | 8 | 1 | 2 | 5 |
| gemini-3.8-flash | D-raw | 6 | 1 | 3 | 2 |
| gemini-3.8-flash | E | 4 | 1 | 3 | 0 |

## Tokens and cost per answer

| Model | Setup | Input | Output | Thinking | USD per answer | USD total |
| --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 522 | 435 | 305 | 0.00202 | 0.040 |
| gemini-3.8-flash | B | 1096 | 668 | 545 | 0.00333 | 0.067 |
| gemini-3.8-flash | C | 1323 | 180 | 28 | 0.00167 | 0.033 |
| gemini-3.8-flash | D-raw | 1415 | 358 | 216 | 0.00240 | 0.048 |
| gemini-3.8-flash | D-reviewed | 1549 | 183 | 37 | 0.00185 | 0.037 |
| gemini-3.8-flash | E | 2532 | 152 | 28 | 0.00247 | 0.049 |
| gemini-3.8-flash | F | 3068 | 144 | 0 | 0.00284 | 0.057 |

## Figures

![accuracy](accuracy.png)
![categories](categories.png)
![comparisons](comparisons.png)
