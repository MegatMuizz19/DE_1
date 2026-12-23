"""The retail sales pipeline: extract -> load -> reference data -> dbt build."""

from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/de1"  # where docker-compose puts our code inside the container
VENV = "/home/airflow/de1-venv/bin"  # the project's own Python and dbt
PYTHON = f"{VENV}/python"

with DAG(
    dag_id="de1_pipeline",
    start_date=datetime(2026, 1, 1),
    schedule=None,  # manual for now; a timetable comes in the next step
    catchup=False,
    max_active_runs=1,  # never two runs at once: both would read the same watermark
    default_args={
        "cwd": PROJECT,  # every task starts in the project folder
        "retries": 2,  # try a failed task twice more...
        "retry_delay": timedelta(seconds=30),  # ...waiting 30 seconds in between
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
