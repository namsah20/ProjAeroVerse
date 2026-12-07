# Cross-check against the BTS delay-cause aggregates

Source: [Airline_Delay_Cause.csv](https://www.kaggle.com/datasets/daryaheyko/airline-on-time-statistics-and-delay-causes-bts). A cell is one year, month, carrier and arrival airport. Only carrier-months present in both publications are compared.

## Share of cells that agree exactly

| Year | Months | Cells | Flights | Cancelled | Diverted | Late arrivals | Late-arrival minutes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2008 | 12 | 18,880 | 99.98% | 100.00% | 100.00% | 99.90% | 99.99% |
| 2019 | 12 | 20,956 | 96.33% | 98.18% | 99.88% | 98.60% | 98.62% |
| 2020 | 12 | 18,784 | 98.28% | 99.09% | 99.92% | 98.56% | 99.46% |
| 2021 | 12 | 19,952 | 98.25% | 99.04% | 99.90% | 99.41% | 99.42% |
| 2022 | 12 | 20,360 | 98.04% | 99.02% | 99.89% | 99.11% | 99.16% |
| 2023 | 12 | 18,605 | 97.69% | 99.25% | 99.89% | 98.73% | 98.73% |
| 2024 | 12 | 18,697 | 98.19% | 99.18% | 99.91% | 99.23% | 99.24% |
| 2025 | 1 | 1,466 | 98.02% | 99.05% | 100.00% | 99.25% | 99.25% |
| All |  | 137,700 | 98.08% | 99.09% | 99.91% | 99.08% | 99.22% |

## Totals over the compared cells

| Year | Measure | Flight files | Aggregate | Difference |
| --- | --- | --- | --- | --- |
| 2008 | Flights | 7,001,922 | 7,001,926 | -4 |
| 2008 | Cancelled | 137,390 | 137,390 | +0 |
| 2008 | Diverted | 17,259 | 17,259 | +0 |
| 2008 | Late arrivals | 1,524,339 | 1,524,341 | -2 |
| 2008 | Late-arrival minutes | 86,622,125 | 86,622,214 | -89 |
| 2019 | Flights | 7,422,037 | 7,422,208 | -171 |
| 2019 | Cancelled | 134,925 | 133,883 | +1,042 |
| 2019 | Diverted | 18,880 | 18,880 | +0 |
| 2019 | Late arrivals | 1,389,253 | 1,389,726 | -473 |
| 2019 | Late-arrival minutes | 95,889,721 | 95,976,585 | -86,864 |
| 2020 | Flights | 4,688,353 | 4,688,371 | -18 |
| 2020 | Cancelled | 281,034 | 280,650 | +384 |
| 2020 | Diverted | 7,744 | 7,744 | +0 |
| 2020 | Late arrivals | 431,921 | 432,060 | -139 |
| 2020 | Late-arrival minutes | 26,909,950 | 26,924,582 | -14,632 |
| 2021 | Flights | 5,995,396 | 5,995,363 | +33 |
| 2021 | Cancelled | 103,060 | 102,663 | +397 |
| 2021 | Diverted | 14,117 | 14,117 | +0 |
| 2021 | Late arrivals | 1,010,332 | 1,010,486 | -154 |
| 2021 | Late-arrival minutes | 66,613,311 | 66,649,765 | -36,454 |
| 2022 | Flights | 6,729,124 | 6,729,213 | -89 |
| 2022 | Cancelled | 181,286 | 180,922 | +364 |
| 2022 | Diverted | 15,826 | 15,826 | +0 |
| 2022 | Late arrivals | 1,376,798 | 1,377,040 | -242 |
| 2022 | Late-arrival minutes | 92,635,169 | 92,710,266 | -75,097 |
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
| 2019 | AX (76,000), C5 (58,052), CP (94,209), EM (8,833), G7 (79,063), KS (1,474), PT (123,054), QX (121,897), ZW (106,894) | none |
| 2020 | AX (18,705), C5 (32,953), CP (15,878), EM (5,090), G7 (38,989), PT (72,359), QX (96,063), ZW (53,989) | none |
| 2021 | C5 (76,666), EM (112), G7 (60,143), PT (99,331), ZW (80,256) | none |
| 2022 | C5 (77,920), G7 (53,947), PT (85,641), ZW (66,787) | none |
| 2023 | C5 (70,809), G7 (45,055), PT (99,047), QX (68,599), YV (88,679), ZW (58,078) | none |
| 2024 | C5 (72,176), G7 (55,011), PT (114,573), QX (82,692), YV (90,942), ZW (52,393) | none |
| 2025 | 9E (18,279), C5 (6,612), G7 (5,575), PT (10,621), QX (7,754), YV (6,628), ZW (3,790) | none |

Loaded months the aggregate does not cover: 11. Aggregate rows without any measure, ignored: 353.
