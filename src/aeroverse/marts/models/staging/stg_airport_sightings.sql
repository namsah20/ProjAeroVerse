-- Every airport appearance in the flights, from both ends of each flight.
select
    flight_date,
    origin_airport_id as airport_id,
    origin_code as airport_code,
    origin_city_name as city_name,
    origin_state as state_code,
    origin_state_name as state_name,
    origin_city_market_id as city_market_id
from {{ ref('stg_flights') }}
union all
select
    flight_date,
    dest_airport_id,
    dest_code,
    dest_city_name,
    dest_state,
    dest_state_name,
    dest_city_market_id
from {{ ref('stg_flights') }}
