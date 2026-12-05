# Load report

A row breaking an error rule is quarantined; a row breaking a warning rule is kept. A row can break several rules, so the counts per rule can add to more than the rows.

| Dataset | Files | Rows in | Quarantined | Passed |
| --- | --- | --- | --- | --- |
| flights 2008 | 12 | 7,009,726 | 4 | 7,009,722 |
| flights 2024 | 12 | 7,079,061 | 1 | 7,079,060 |
| flights 2025 | 12 | 7,001,619 | 1 | 7,001,618 |
| lookups/airlines | 1 | 1,781 | 0 | 1,781 |
| lookups/airports | 1 | 6,923 | 0 | 6,923 |
| lookups/carrier_history | 1 | 2,078 | 0 | 2,078 |
| lookups/city_markets | 1 | 6,189 | 0 | 6,189 |
| all | 40 | 21,107,377 | 6 | 21,107,371 |

## Quarantined rows per rule

| Rule | Rows |
| --- | --- |
| required:flight_number | 1 |
| rule:arrival_delay_only_when_completed | 1 |
| unique:exact_duplicate | 4 |

## Warnings per rule (rows kept)

| Rule | Rows |
| --- | --- |
| rule:arrival_delay_plausible | 30 |
| rule:delay_causes_sum_to_arrival_delay | 14 |
| rule:late_arrivals_report_causes | 2 |
| rule:scheduled_duration_plausible | 948 |
| unique:duplicate_flight_key | 2 |
| unique:repeated_code | 458 |
