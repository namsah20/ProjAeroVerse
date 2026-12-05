# Business definitions

These are the agreed meanings of the terms analysts use. They decide what the correct answer to a
question is. Reference SQL for every question follows them.

## Flights

- **Flights** or **scheduled flights**: every row, including cancelled and diverted flights.
- **Operated** or **flown** flights: flights that were not cancelled (diverted ones count).
- **Completed** flights: neither cancelled nor diverted.

## Performance measures

- **On-time rate**: completed flights arriving less than 15 minutes late, divided by completed
  flights. Cancelled and diverted flights are not in the denominator, unless the question asks for a
  share "of scheduled flights"; then they are in the denominator and do not count as on time.
- **Delay rate** (arrival delay rate): completed flights arriving 15 or more minutes late, divided
  by completed flights.
- **Cancellation rate**: cancelled flights divided by scheduled flights.
- **Diversion rate**: diverted flights divided by scheduled flights.
- **Average arrival delay**: mean arrival delay in minutes over completed flights. Early arrivals
  count as negative minutes.
- **Average departure delay**: mean departure delay in minutes over operated flights that have one.
  Early departures count as negative minutes. Cancelled flights are excluded even when they have a
  recorded departure delay.
- **Delay cause share**: minutes attributed to one cause divided by the minutes attributed to all
  five causes. Causes are recorded only for flights that arrived 15 or more minutes late.

## Time

- **Winter of year Y**: December of year Y-1 together with January and February of year Y.
- **Spring, summer, fall of year Y**: March to May, June to August, September to November.
- **Weekend**: Saturday and Sunday.
- Dates are the local date of the scheduled departure.
- The data covers the calendar years 2008, 2024 and 2025 only.

## Airlines

- An airline is identified by its DOT airline ID, not by its two-letter code. A code can belong to
  different airlines in different years: `OH` was Comair in 2008 and is PSA Airlines in 2024-2025.
- A code used **with a year** means the airline that flew under it in that year.
- A code used **without any year** means the airline that uses it most recently. Its flights are
  that airline's only, never those of an earlier holder of the code.

## Places

- **New York** or **New York City** as a place flown from or to: the New York City metropolitan
  market, which includes Newark (EWR) in New Jersey and the other airports of that city market.
- **New York State** (or "the state of New York"): airports located in the state NY.
- Any other city named without "state" means its city market.
- **Northeast, Midwest, South, West**: US Census regions of the airport's state.
- **From** a place refers to the origin airport; **to** or **into** refers to the destination.
  Flights **at** an airport means departures from it, unless arrivals are mentioned.

## How answers are reported

- Rates and shares are percentages from 0 to 100, rounded to two decimals.
- Averages are rounded to two decimals.
- Return only the columns the question asks for.
