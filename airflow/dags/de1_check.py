"""Checks that Airflow can run our project code and reach the API, storage and database."""

from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/de1"  # where docker-compose puts our code inside the container
VENV = "/home/airflow/de1-venv/bin"  # the project's own Python and dbt

with DAG(
    dag_id="de1_check",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    tags=["de1"],
):
    check_storage = BashOperator(
        task_id="check_storage",
        bash_command=f"cd {PROJECT} && {VENV}/python src/storage.py --check",
    )
    check_database = BashOperator(
        task_id="check_database",
        bash_command=f"cd {PROJECT} && {VENV}/dbt debug --project-dir dbt --profiles-dir dbt",
    )

    check_api = BashOperator(
        task_id="check_api",
        # "api" is the service name in docker-compose. --fail turns an HTTP error into a red task.
        bash_command="curl --fail --silent --show-error http://api:8000/transactions?limit=1",
        retries=3,  # try again if the API is still starting
        retry_delay=timedelta(seconds=10),
    )

    check_api >> check_storage >> check_database
