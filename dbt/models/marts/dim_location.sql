-- One row per sales region.
-- The source has no other details about a place, and its stores are not tied to a region,
-- so store_id stays on fct_sales.

select distinct region
from {{ ref('int_sales_enriched') }}
