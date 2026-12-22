-- One row per sale: what happened and the numbers. Names and descriptions live in the
-- dim_ tables; join on customer_id, product_id, region or date_day to get them.

select
    transaction_id,
    transaction_date,
    transaction_date::date as date_day,    -- join to dim_date
    customer_id,
    product_id,
    region,                              -- join to dim_location
    store_id,
    order_status,
    sales_channel,
    payment_method,
    quantity,
    unit_price,          -- price actually charged on this sale
    discount_pct,
    shipping_cost,
    total_amount,
    updated_at
from {{ ref('int_sales_enriched') }}
