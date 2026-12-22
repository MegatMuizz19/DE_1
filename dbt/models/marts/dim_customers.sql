-- One row per customer, with the details from their most recent sale.
-- There is no separate customer table in the source, so customers come from the clean sales.

select distinct on (customer_id)
    customer_id,
    customer_name,
    customer_email,
    customer_segment,
    region
from {{ ref('int_sales_enriched') }}
order by customer_id, transaction_date desc, updated_at desc nulls last, transaction_id
