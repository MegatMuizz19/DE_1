-- The clean sales: one row per transaction, newest version only, and only if it passed
-- every rule. The category gets its standard spelling from the product list.
-- This replaces clean.transactions, which validate.py builds.

with latest as (

    -- the newest version of each transaction, good or bad
    select distinct on (transaction_id) *
    from {{ ref('stg_transactions') }}
    order by transaction_id, updated_at desc nulls last, batch_id desc, source_row_number

),

categories as (

    select distinct category from {{ ref('stg_products') }}

),

quarantined as (

    select distinct batch_id, source_row_number from {{ ref('int_quarantine') }}

)

select
    l.transaction_id,
    l.transaction_date,
    l.order_status,
    l.sales_channel,
    l.store_id,
    l.payment_method,
    l.customer_id,
    l.customer_name,
    l.customer_email,
    l.customer_segment,
    l.region,
    l.product_id,
    l.product_name,
    c.category,
    l.brand,
    l.unit_price::numeric(10, 2) as unit_price,
    l.quantity,
    l.discount_pct::numeric(5, 2) as discount_pct,
    l.shipping_cost::numeric(10, 2) as shipping_cost,
    l.total_amount::numeric(12, 2) as total_amount,
    l.updated_at,
    l.batch_id,
    l.source_row_number

from latest as l
inner join categories as c
    on lower(c.category) = lower(btrim(l.category))
where not exists (
    -- the newest version failed a rule: leave the whole transaction out
    select 1
    from quarantined as q
    where q.batch_id = l.batch_id and q.source_row_number = l.source_row_number
)
