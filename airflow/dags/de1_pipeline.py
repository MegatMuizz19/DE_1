"""The retail sales pipeline: extract -> load -> reference data -> dbt build."""

from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/de1"  # where docker-compose puts our code inside the container
VENV = "/home/airflow/de1-venv/bin"  # the project's own Python and dbt
PYTHON = f"{VENV}/python"

with DAG(
    dag_id="de1_pipeline",
    # The time zone on start_date is the one the schedule below is read in.
    start_date=pendulum.datetime(2026, 1, 1, tz="Asia/Kuala_Lumpur"),
    schedule="0 9 * * *",  # every day at 09:00 (minute hour day month weekday)
    catchup=False,  # do not run once for every day since start_date
    max_active_runs=1,  # never two runs at once: both would read the same watermark
    default_args={
        "cwd": PROJECT,  # every task starts in the project folder
        "retries": 3,  # try a failed task three more times...
        "retry_delay": timedelta(minutes=1),  # ...waiting a minute in between
    },
    tags=["de1"],
):
    # Ask the API for rows newer than the watermark and put the batch in S3.
    extract = BashOperator(
        task_id="extract",
        bash_command=f"{PYTHON} src/ingestion/extract_from_api.py --base-url http://api:8000",
    )
    # Load new batch files from S3 into raw.transactions and move the watermark.
    load = BashOperator(task_id="load", bash_command=f"{PYTHON} src/load.py")
    # Refresh the product list. Safe to run every time.
    load_reference = BashOperator(
        task_id="load_reference", bash_command=f"{PYTHON} src/load_reference.py"
    )
    # Build and test all the dbt models.
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=f"{VENV}/dbt build --project-dir dbt --profiles-dir dbt",
        retries=0,  # a failed data test will not fix itself by trying again
    )

    extract >> load >> load_reference >> dbt_build
