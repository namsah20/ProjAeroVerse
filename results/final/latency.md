# Latency: final

Time per answer on development questions, one fresh call at a time, measured 2026-12-06 on Darwin arm64 at commit f1e419d. Timings depend on the machine, the network and the service on that day. They are not part of the accuracy results.

Context: building the prompt. Model: waiting for replies, including any repair or retry call. Check and run: validating and executing the SQL, with a warm file cache. Waits after failed attempts are left out.

| Model | Setup | Answers | Median total (s) | Slowest (s) | Median model (s) | Median context (ms) | Median check and run (ms) | Median input tokens | Calls | Failed attempts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.8-flash | A | 5 | 3.25 | 4.23 | 3.22 | 0.1 | 35 | 518 | 5 | 0 |
| gemini-3.8-flash | B | 5 | 5.32 | 13.93 | 5.29 | 0.1 | 46 | 1092 | 5 | 0 |
| gemini-3.8-flash | C | 5 | 2.21 | 3.64 | 2.15 | 0.9 | 34 | 1050 | 5 | 0 |
| gemini-3.8-flash | D-raw | 5 | 2.26 | 4.93 | 2.22 | 1.0 | 36 | 1386 | 5 | 0 |
| gemini-3.8-flash | D-reviewed | 5 | 2.17 | 3.96 | 2.14 | 1.0 | 39 | 1449 | 5 | 0 |
| gemini-3.8-flash | E | 5 | 2.64 | 4.82 | 2.61 | 0.4 | 35 | 2586 | 5 | 0 |
| gemini-3.8-flash | F | 5 | 2.83 | 4.13 | 2.80 | 0.2 | 34 | 3064 | 5 | 0 |
| gemini-3.5-flash-lite | A | 5 | 0.78 | 1.84 | 0.76 | 0.1 | 31 | 518 | 5 | 0 |
| gemini-3.5-flash-lite | B | 5 | 1.16 | 3.88 | 1.11 | 0.2 | 30 | 1092 | 5 | 0 |
| gemini-3.5-flash-lite | C | 5 | 0.72 | 0.95 | 0.69 | 0.9 | 32 | 1050 | 5 | 0 |
| gemini-3.5-flash-lite | D-raw | 5 | 0.76 | 0.86 | 0.74 | 1.4 | 22 | 1386 | 5 | 0 |
| gemini-3.5-flash-lite | D-reviewed | 5 | 0.97 | 2.08 | 0.92 | 1.0 | 29 | 1449 | 5 | 0 |
| gemini-3.5-flash-lite | E | 5 | 0.85 | 3.85 | 0.84 | 0.2 | 34 | 2586 | 5 | 0 |
| gemini-3.5-flash-lite | F | 5 | 0.78 | 2.51 | 0.75 | 0.2 | 35 | 3064 | 5 | 0 |

Answers timed: 70. Cost of these answers: $0.1002.
