-- Staging: one row for every row in raw.transactions, with real data types.
-- Nothing is filtered out here; the quality rules come in the next layer.
-- A value that cannot be converted becomes NULL, so one bad row never stops the run.

with source as (

    select * from {{ source('raw', 'transactions') }}

)

select
    -- which raw row this came from
    batch_id,
    source_row_number,

    -- text columns, unchanged
    transaction_id,
    order_status,
    sales_channel,
    store_id,
    payment_method,
    customer_id,
    customer_name,
    customer_email,
    customer_segment,
    region,
    product_id,
    product_name,
    category,
    brand,

    -- dates: right shape first, then a real calendar date (rejects 2025-02-30)
    case
        when transaction_date ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             and pg_input_is_valid(transaction_date, 'timestamp')
        then transaction_date::timestamp
    end as transaction_date,
    case
        when pg_input_is_valid(updated_at, 'timestamp') then updated_at::timestamp
    end as updated_at,

    -- numbers
    case
        when btrim(quantity) ~ '^-?[0-9]+$' then btrim(quantity)::int
    end as quantity,
    case
        when btrim(unit_price) ~ '^-?[0-9]+([.][0-9]+)?$' then btrim(unit_price)::numeric
    end as unit_price,
    case
        when btrim(discount_pct) ~ '^-?[0-9]+([.][0-9]+)?$' then btrim(discount_pct)::numeric
    end as discount_pct,
    case
        when btrim(shipping_cost) ~ '^-?[0-9]+([.][0-9]+)?$' then btrim(shipping_cost)::numeric
    end as shipping_cost,
    case
        when btrim(total_amount) ~ '^-?[0-9]+([.][0-9]+)?$' then btrim(total_amount)::numeric
    end as total_amount,

    -- original price text: a later rule needs to know if it was empty
    unit_price as unit_price_raw

from source
