-- Temporary test while moving from validate.py to dbt.
-- Returns every failure that only ONE of the two found. No rows = they agree.
-- Run `python src/validate.py` first so both look at the same raw data.
with dbt_results as (

    select batch_id, source_row_number, rule_name from {{ ref('int_quarantine') }}

),

python_results as (

    select batch_id, source_row_number, rule_name from {{ source('quality', 'quarantine') }}

)

select 'only in dbt' as found_by, *
from (select * from dbt_results except select * from python_results) as a

union all

select 'only in python' as found_by, *
from (select * from python_results except select * from dbt_results) as b
