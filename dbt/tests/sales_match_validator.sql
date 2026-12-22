-- Temporary test while moving from validate.py to dbt.
-- Compares every column of the two clean tables. No rows = they are identical.
-- Run `python src/validate.py` first.
with dbt_results as (

    select
        transaction_id, transaction_date, order_status, sales_channel, store_id, payment_method,
        customer_id, customer_name, customer_email, customer_segment, region,
        product_id, product_name, category, brand,
        unit_price, quantity, discount_pct, shipping_cost, total_amount,
        batch_id, source_row_number
    from {{ ref('int_sales_enriched') }}

),

python_results as (

    select
        transaction_id, transaction_date, order_status, sales_channel, store_id, payment_method,
        customer_id, customer_name, customer_email, customer_segment, region,
        product_id, product_name, category, brand,
        unit_price, quantity, discount_pct, shipping_cost, total_amount,
        batch_id, source_row_number
    from {{ source('clean', 'transactions') }}

)

select 'only in dbt' as found_by, *
from (select * from dbt_results except select * from python_results) as a

union all

select 'only in python' as found_by, *
from (select * from python_results except select * from dbt_results) as b
