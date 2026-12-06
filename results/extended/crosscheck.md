# Cross-check against the BTS delay-cause aggregates

Source: [Airline_Delay_Cause.csv](https://www.kaggle.com/datasets/daryaheyko/airline-on-time-statistics-and-delay-causes-bts). A cell is one year, month, carrier and arrival airport. Only carrier-months present in both publications are compared.

## Share of cells that agree exactly

| Year | Months | Cells | Flights | Cancelled | Diverted | Late arrivals | Late-arrival minutes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2008 | 12 | 18,880 | 99.98% | 100.00% | 100.00% | 99.90% | 99.99% |
| 2023 | 12 | 18,605 | 97.69% | 99.25% | 99.89% | 98.73% | 98.73% |
| 2024 | 12 | 18,697 | 98.19% | 99.18% | 99.91% | 99.23% | 99.24% |
| 2025 | 1 | 1,466 | 98.02% | 99.05% | 100.00% | 99.25% | 99.25% |
| All |  | 57,648 | 98.61% | 99.47% | 99.93% | 99.29% | 99.32% |

## Totals over the compared cells

| Year | Measure | Flight files | Aggregate | Difference |
| --- | --- | --- | --- | --- |
| 2008 | Flights | 7,001,922 | 7,001,926 | -4 |
| 2008 | Cancelled | 137,390 | 137,390 | +0 |
| 2008 | Diverted | 17,259 | 17,259 | +0 |
| 2008 | Late arrivals | 1,524,339 | 1,524,341 | -2 |
| 2008 | Late-arrival minutes | 86,622,125 | 86,622,214 | -89 |
| 2023 | Flights | 6,847,898 | 6,848,472 | -574 |
| 2023 | Cancelled | 87,943 | 87,657 | +286 |
| 2023 | Diverted | 16,552 | 16,555 | -3 |
| 2023 | Late arrivals | 1,386,699 | 1,387,033 | -334 |
| 2023 | Late-arrival minutes | 95,698,409 | 95,768,225 | -69,816 |
| 2024 | Flights | 7,079,060 | 7,079,181 | -121 |
| 2024 | Cancelled | 96,315 | 96,084 | +231 |
| 2024 | Diverted | 17,499 | 17,499 | +0 |
| 2024 | Late arrivals | 1,449,966 | 1,450,149 | -183 |
| 2024 | Late-arrival minutes | 103,795,018 | 103,835,662 | -40,644 |
| 2025 | Flights | 539,747 | 539,754 | -7 |
| 2025 | Cancelled | 16,312 | 16,296 | +16 |
| 2025 | Diverted | 1,166 | 1,166 | +0 |
| 2025 | Late arrivals | 98,130 | 98,144 | -14 |
| 2025 | Late-arrival minutes | 6,943,994 | 6,946,286 | -2,292 |

## Coverage gaps

| Year | Carriers only in the aggregate (flights) | Carriers only in the flight files |
| --- | --- | --- |
| 2008 | AQ (7,800) | KH (7,800) |
| 2023 | C5 (70,809), G7 (45,055), PT (99,047), QX (68,599), YV (88,679), ZW (58,078) | none |
| 2024 | C5 (72,176), G7 (55,011), PT (114,573), QX (82,692), YV (90,942), ZW (52,393) | none |
| 2025 | 9E (18,279), C5 (6,612), G7 (5,575), PT (10,621), QX (7,754), YV (6,628), ZW (3,790) | none |

Loaded months the aggregate does not cover: 11. Aggregate rows without any measure, ignored: 128.
