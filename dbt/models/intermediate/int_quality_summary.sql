-- How many rows each rule rejected, out of all raw rows.
select
    rule_name,
    count(*) as rows_failed,
    (select count(*) from {{ ref('stg_transactions') }}) as rows_checked
from {{ ref('int_quarantine') }}
group by rule_name
