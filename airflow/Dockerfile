# The official Airflow image, plus our project's libraries.
FROM apache/airflow:3.4.1

# The libraries go in their own virtual environment, so their versions
# can never clash with the versions Airflow itself needs.
COPY pyproject.toml /tmp/pyproject.toml
# pyproject.toml says which libraries we need; constraints.txt fixes their exact versions.
COPY airflow/constraints.txt /tmp/constraints.txt
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('/tmp/pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && python -m venv /home/airflow/de1-venv \
    && PIP_USER=false /home/airflow/de1-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt -c /tmp/constraints.txt
