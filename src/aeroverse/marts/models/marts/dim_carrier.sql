-- One row per DOT airline ID. A two-letter code can belong to different airlines over time.
with flown as (
    select
        carrier_dot_id,
        arg_max(carrier_code, flight_date) as carrier_code,
        min(flight_date) as first_flight_date,
        max(flight_date) as last_flight_date
    from {{ ref('stg_flights') }}
    group by carrier_dot_id
)

select
    flown.carrier_dot_id as carrier_key,
    flown.carrier_code,
    -- Lookup descriptions look like "Airline Name: XY" or "Airline Name: XY (1)".
    regexp_replace(airlines.description, ': [^:]*$', '') as carrier_name,
    flown.first_flight_date,
    flown.last_flight_date
from flown
left join {{ ref('stg_airlines') }} as airlines on airlines.code = flown.carrier_dot_id
