# What the data contracts catch

One real month (2025-12) of 582,304 flights. Of the rows the contract did not flag, 20,000 were copied once per defect, and 100 rows of the copy were damaged in the way described. A row is caught when it is quarantined or carries a warning; 'by its rule' counts only the rule that should notice. A defect with no rule is one that no row-level check can see.

| Defect | What went wrong | Rule that should notice | Does | Damaged | Caught | By its rule | Quarantined |
| --- | --- | --- | --- | --- | --- | --- | --- |
| wrong_month | The month disagrees with the file the row came from | rule:matches_file_month | error | 100 | 100% | 100% | 100 |
| day_of_month_off | The day of the month disagrees with the date | rule:date_parts_match | error | 100 | 100% | 100% | 100 |
| date_not_a_date | The flight date is not a date | cast:flight_date | error | 100 | 100% | 100% | 100 |
| time_not_hhmm | A scheduled time is not a clock time | rule:scheduled_times_are_hhmm | error | 100 | 100% | 100% | 100 |
| cancelled_without_a_reason | A cancelled flight has no cancellation code | rule:cancellation_code_iff_cancelled | error | 100 | 100% | 100% | 100 |
| reason_on_a_flown_flight | A flight that flew has a cancellation code | rule:cancellation_code_iff_cancelled | error | 100 | 100% | 100% | 100 |
| unknown_cancellation_code | A cancellation code is not A, B, C or D | rule:cancellation_code_iff_cancelled | error | 100 | 100% | 100% | 100 |
| cancelled_and_diverted | A flight is both cancelled and diverted | rule:not_both_cancelled_and_diverted | error | 100 | 100% | 100% | 100 |
| arrival_delay_missing | A flight that landed has no arrival delay | rule:arrival_delay_only_when_completed | error | 100 | 100% | 100% | 100 |
| arrival_delay_on_a_cancelled_flight | A cancelled flight has an arrival delay | rule:arrival_delay_only_when_completed | error | 100 | 100% | 100% | 100 |
| late_flag_flipped | The 15-minute arrival flag contradicts the arrival delay | rule:arr_del15_matches_delay | error | 100 | 100% | 100% | 100 |
| departure_flag_flipped | The 15-minute departure flag contradicts the departure delay | rule:dep_del15_matches_delay | error | 100 | 100% | 100% | 100 |
| zero_distance | A flight covers no distance | rule:positive_distance | error | 100 | 100% | 100% | 100 |
| text_in_a_number | An arrival delay is text | cast:arr_delay | error | 100 | 100% | 100% | 100 |
| fraction_in_a_whole_number | A distance in whole miles has a fraction | cast:distance | error | 100 | 100% | 100% | 100 |
| origin_missing | The origin airport code is missing | required:origin_code | error | 100 | 100% | 100% | 100 |
| unknown_airline_id | The airline id is not in the airlines lookup | rule:known_airline_id | error | 100 | 100% | 100% | 100 |
| unknown_airport_id | The origin airport id is not in the airports lookup | rule:known_origin_airport | error | 100 | 100% | 100% | 100 |
| row_repeated | A whole row appears twice | unique:exact_duplicate | error | 100 | 100% | 100% | 100 |
| flight_repeated_with_another_tail | The same flight appears twice, the second time with another aircraft | unique:duplicate_flight_key | warn | 100 | 100% | 100% | 0 |
| delay_causes_do_not_add_up | The five delay causes do not sum to the arrival delay | rule:delay_causes_sum_to_arrival_delay | warn | 100 | 100% | 100% | 0 |
| late_arrival_without_causes | A late arrival has no delay causes | rule:late_arrivals_report_causes | warn | 100 | 100% | 100% | 0 |
| scheduled_duration_impossible | The scheduled duration is five minutes | rule:scheduled_duration_plausible | warn | 100 | 100% | 100% | 0 |
| arrival_delay_implausible | An arrival is nearly seven days late, with the flag set to match | rule:arrival_delay_plausible | warn | 100 | 100% | 100% | 0 |
| flies_to_where_it_started | Origin and destination are the same airport | rule:origin_differs_from_destination | warn | 100 | 100% | 100% | 0 |
| negative_elapsed_time | The elapsed time is negative | rule:arrival_after_departure | warn | 100 | 100% | 100% | 0 |
| air_time_over_elapsed_time | The time in the air exceeds the time elapsed | rule:air_time_within_elapsed | warn | 100 | 100% | 100% | 0 |
| unknown_city_market | The origin city market is not in the lookup | rule:known_origin_city_market | warn | 100 | 100% | 100% | 0 |
| unknown_carrier_code | The carrier code is not in the carrier history | rule:known_carrier_code | warn | 100 | 100% | 100% | 0 |
| day_of_week_wrong | The day of the week disagrees with the date | none | none | 100 | 0% | 0% | 0 |
| origin_and_destination_swapped | The two airports are swapped, each consistent in itself | none | none | 100 | 0% | 0% | 0 |
| small_delay_shift | An on-time arrival is recorded five minutes later and is still on time | none | none | 100 | 0% | 0% | 0 |
| another_real_airline | The row belongs to another airline that the lookup lists | none | none | 100 | 0% | 0% | 0 |

- Defects a rule should refuse: 19; caught every time: 19.
- Defects a rule should count: 10; caught every time: 10.
- Defects no rule can see: 4; rows flagged: 0 of 400.

## The untouched month

0 of 582,304 rows were quarantined; a file stops the load when more than 0.50% of its rows are. Warnings on the real month:

- rule:scheduled_duration_plausible: 2
