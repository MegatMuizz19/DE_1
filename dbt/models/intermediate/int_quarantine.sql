-- One row for every (raw row, rule it broke). A row that breaks two rules appears twice.
-- These are the same 10 rules as src/validate.py.

with transactions as (

    select * from {{ ref('stg_transactions') }}

),

products as (

    select * from {{ ref('stg_products') }}

)

select
    t.batch_id,
    t.source_row_number,
    t.transaction_id,
    rules.rule_name,
    rules.reason

from transactions as t

-- check each row against the whole list of rules, then keep only the failures
cross join lateral (
    values
    (
        'missing_customer_id',
        'customer_id is empty',
        t.customer_id is null or btrim(t.customer_id) = ''
    ),
    (
        'negative_quantity',
        'quantity is below 0',
        t.quantity < 0
    ),
    (
        'null_price',
        'unit_price is empty',
        t.unit_price_raw is null or btrim(t.unit_price_raw) = ''
    ),
    (
        'invalid_discount',
        'discount_pct is below 0 or above 100',
        t.discount_pct not between 0 and 100
    ),
    (
        'unknown_region',
        'region is empty or not one of North, South, East, West, Central',
        t.region is null or t.region not in ('North', 'South', 'East', 'West', 'Central')
    ),
    (
        'invalid_email',
        'customer_email is empty or not a valid address',
        t.customer_email is null
        or t.customer_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'
    ),
    (
        'total_amount_mismatch',
        'total_amount does not equal price x quantity x (1 - discount) + shipping',
        -- only when the inputs are sensible; bad inputs have their own rules
        t.quantity > 0
        and t.discount_pct between 0 and 100
        and abs(
            t.total_amount
            - (t.unit_price * t.quantity * (1 - t.discount_pct / 100) + t.shipping_cost)
        ) > 0.01
    ),
    (
        'malformed_date',
        'transaction_date is empty, not YYYY-MM-DD HH:MM:SS, or not a real date',
        t.transaction_date is null
    ),
    (
        'invalid_product_id',
        'product_id is empty or not in the product list',
        t.product_id is null
        or not exists (select 1 from products as p where p.product_id = t.product_id)
    ),
    (
        'unknown_category',
        'category is empty or not a known category (ignoring spaces and casing)',
        t.category is null
        or not exists (
            select 1 from products as p where lower(p.category) = lower(btrim(t.category))
        )
    )
) as rules (rule_name, reason, failed)

where rules.failed
