select
    flight_date,
    year(flight_date) as year,
    quarter(flight_date) as quarter,
    month(flight_date) as month,
    monthname(flight_date) as month_name,
    day(flight_date) as day_of_month,
    isodow(flight_date) as day_of_week,
    dayname(flight_date) as day_name,
    isodow(flight_date) in (6, 7) as is_weekend
from (select distinct flight_date from {{ ref('stg_flights') }})
