-- One row per airport ID, using the attributes from its most recent flight.
with latest as (
    select
        airport_id,
        arg_max(airport_code, flight_date) as airport_code,
        arg_max(city_name, flight_date) as city_name,
        arg_max(state_code, flight_date) as state_code,
        arg_max(state_name, flight_date) as state_name,
        arg_max(city_market_id, flight_date) as city_market_id
    from {{ ref('stg_airport_sightings') }}
    group by airport_id
)

select
    latest.airport_id,
    latest.airport_code,
    -- Lookup descriptions look like "City, ST: Airport Name".
    regexp_replace(airports.description, '^[^:]*: ', '') as airport_name,
    latest.city_name,
    latest.state_code,
    latest.state_name,
    latest.city_market_id,
    markets.description as city_market_name,
    regions.census_region,
    regions.census_division
from latest
left join {{ ref('stg_airports') }} as airports on airports.code = latest.airport_id
left join {{ ref('stg_city_markets') }} as markets on markets.code = latest.city_market_id
left join {{ ref('state_region') }} as regions on regions.state_code = latest.state_code
