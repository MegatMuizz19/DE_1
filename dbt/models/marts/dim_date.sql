-- One row per calendar day, for every full year that has sales.
-- It includes days with no sales, so a report can show them as zero instead of skipping them.

with years as (

    select
        date_trunc('year', min(transaction_date)) as first_day,
        date_trunc('year', max(transaction_date)) + interval '1 year - 1 day' as last_day
    from {{ ref('int_sales_enriched') }}

),

days as (

    select generate_series(first_day, last_day, interval '1 day')::date as date_day
    from years

)

select
    date_day,
    extract(year from date_day)::int as year,
    extract(quarter from date_day)::int as quarter,
    extract(month from date_day)::int as month,
    to_char(date_day, 'FMMonth') as month_name,
    extract(day from date_day)::int as day_of_month,
    extract(isodow from date_day)::int as day_of_week,    -- 1 = Monday, 7 = Sunday
    to_char(date_day, 'FMDay') as day_name,
    extract(isodow from date_day) in (6, 7) as is_weekend
from days
