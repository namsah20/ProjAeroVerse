# Judgement calls in the curated layer

Each row is a choice between readings that a reasonable analyst could defend. The layer records the
chosen reading as the entry's `description` and the others under `alternatives`. Neither
`alternatives`, `source` nor `denominator` is shown to the model. The reference SQL of every
question follows the chosen readings, which are also written in
[business_rules.md](business_rules.md).

| # | Term | Chosen reading | Other valid readings |
| --- | --- | --- | --- |
| 1 | Flights | Every scheduled row; "operated" includes diverted flights | Only flights that flew |
| 2 | On-time rate | Arrived under 15 minutes late, out of completed flights; out of scheduled flights only if asked | Out of scheduled flights; on-time departure |
| 3 | Delay rate | Arrived 15 or more minutes late, out of completed flights | Out of scheduled flights; departure delay |
| 4 | Cancellation and diversion rates | Out of scheduled flights | Out of operated flights |
| 5 | Average arrival delay | Completed flights, early arrivals negative | Early arrivals as zero; late flights only |
| 6 | Average departure delay | Operated flights; cancelled ones excluded even with a recorded delay | Include them; early departures as zero |
| 7 | Delay cause share | Share of the minutes attributed to all five causes | Share of delayed flights with that cause |
| 8 | Winter of year Y | December of Y-1 to February of Y | December of Y to February of Y+1; three months of one calendar year |
| 9 | Other seasons | Whole months (March to May and so on) | Solstice and equinox boundaries |
| 10 | Weekend | Saturday and Sunday | Friday evening to Sunday |
| 11 | Airline | The DOT airline ID, not the code | The code, merging all its holders |
| 12 | Code without a year | Its most recent holder only | Every airline that used it |
| 13 | New York | The metro market, including Newark | New York State; JFK, LGA and EWR only |
| 14 | Other cities | The whole metro market | The main airport only |
| 15 | Regions | US Census regions of the airport's state; territories outside the four | FAA or other groupings |
| 16 | From, to, at | Origin, destination, departures | "At" counting arrivals too |
| 17 | Numbers | Rates 0 to 100 and averages, two decimals | Proportions, unrounded |

## What the layer does not define

- **Holidays.** No holiday calendar is loaded or defined.
- **Relative dates** such as "last year" or "last month". The data ends in December 2025, so these
  need an agreed reference date.
- **Distance.** The column is described, but there is no distance metric.
- Departure-side rates, and whether territories belong in regional breakdowns.
- The example SQL of the winter rule covers winter 2025 only; other years follow the description.

These were left out when the layer was frozen. Adding them after the test run would be tuning on
the test set.

## Differences from the original layer design

- The files are `tables`, `metrics`, `dimensions`, `joins` and `rules`. `tables.yaml` is the mapping
  of concepts to physical tables, synonyms sit on each entry, and there is no separate ontology.
- An entry's `name` is its id.
- The retriever matches names and synonyms, not descriptions.
- The curated layer was written without porting files from the feasibility test.
