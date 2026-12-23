"""First DAG: two tiny tasks, to check that Airflow works before adding the real pipeline."""

from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="de1_hello",
    start_date=datetime(2026, 1, 1),
    schedule=None,  # only runs when you press the Trigger button
    catchup=False,  # never "catch up" on past dates
    tags=["de1"],
):
    say_hello = BashOperator(task_id="say_hello", bash_command="echo 'Hello from DE_1'")
    say_done = BashOperator(task_id="say_done", bash_command="echo 'Second task done'")

    say_hello >> say_done  # ">>" means: run say_hello first, then say_done
