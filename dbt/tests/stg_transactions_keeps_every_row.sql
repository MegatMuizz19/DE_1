-- A dbt test passes when its query returns no rows.
-- This one returns a row if staging lost or added rows compared with raw.
select raw_rows, staging_rows
from (
    select
        (select count(*) from {{ source('raw', 'transactions') }}) as raw_rows,
        (select count(*) from {{ ref('stg_transactions') }}) as staging_rows
) as counts
where raw_rows <> staging_rows
