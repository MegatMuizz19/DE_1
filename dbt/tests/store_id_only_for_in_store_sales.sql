-- An in-store sale must name its store, and online or app sales must not have one.
-- A dbt test fails when its query returns rows, so this selects the rows that are wrong.

select transaction_id, sales_channel, store_id
from {{ ref('fct_sales') }}
where (sales_channel = 'in_store') <> (coalesce(store_id, '') <> '')
