"""End-to-end test of the dbt models against the data generator's answer key.

Needs PostgreSQL running (docker compose up -d), otherwise it is skipped. It works in a
throwaway database called retail_test, so your real data is never touched.
"""

import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest
from faker import Faker
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "data_generation"))
import generate_synthetic_transactions as gen  # noqa: E402

import load  # noqa: E402

TEST_DB = "retail_test"


@pytest.fixture()
def test_database(monkeypatch):
    """Create an empty retail_test database with the source tables; drop it afterwards."""
    try:
        admin = psycopg.connect(
            make_conninfo(load.get_connection_string(), dbname="postgres"),
            autocommit=True,
            connect_timeout=3,
        )
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL not reachable")
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {TEST_DB}")
    monkeypatch.setenv("POSTGRES_DB", TEST_DB)  # load.py and dbt now use the test database
    monkeypatch.setenv("POSTGRES_PASSWORD", os.environ.get("POSTGRES_PASSWORD", "de_password"))
    with psycopg.connect(load.get_connection_string(), autocommit=True) as conn:
        for name in ("001_raw_schema.sql", "003_ref_schema.sql"):
            conn.execute((ROOT / "sql" / name).read_text(encoding="utf-8"))
    yield
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.close()


def run_dbt(tmp_path: Path) -> None:
    dbt = shutil.which("dbt", path=str(Path(sys.executable).parent))
    assert dbt, 'dbt is not installed: pip install -e ".[dev]"'
    result = subprocess.run(
        [
            dbt, "build",
            "--project-dir", str(ROOT / "dbt"),
            "--profiles-dir", str(ROOT / "dbt"),
            "--target-path", str(tmp_path / "target"),
            "--log-path", str(tmp_path / "logs"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_dbt_matches_the_generators_answer_key(test_database, tmp_path):
    """Generate 5,000 dirty rows, run dbt, compare with the list of planted defects."""
    random.seed(42)
    Faker.seed(42)
    truth = gen.generate_clean_transactions()
    dirty, report = gen.inject_defects(truth)

    csv_path = tmp_path / "transactions_pytest_big.csv"
    dirty.to_csv(csv_path, index=False)
    products = truth.drop_duplicates("product_id")[
        ["product_id", "product_name", "category", "brand", "unit_price"]
    ]
    with psycopg.connect(load.get_connection_string()) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO ref.products (product_id, product_name, category, brand, unit_price) "
                "VALUES (%s, %s, %s, %s, %s)",
                [tuple(str(v) for v in r) for r in products.itertuples(index=False)],
            )
        load.load_file(conn, csv_path)

    run_dbt(tmp_path)

    with psycopg.connect(load.get_connection_string()) as db:
        # 1. every planted "reject" defect was caught by its own rule, and nothing extra
        bad_ids: set[str] = set()
        for name in report:
            if name in ("inconsistent_category_casing", "duplicate_transaction_id"):
                continue  # these two are fixed, not rejected
            got = {
                r[0]
                for r in db.execute(
                    "SELECT transaction_id FROM intermediate.int_quarantine WHERE rule_name = %s",
                    (name,),
                )
            }
            want = set(report[name]["transaction_ids"])
            assert got == want, f"{name}: missed={sorted(want - got)} extra={sorted(got - want)}"
            bad_ids |= want

        # 2. the sales table holds exactly the good transactions, once each
        rows = db.execute(
            "SELECT transaction_id, quantity, unit_price, total_amount, "
            "to_char(transaction_date, 'YYYY-MM-DD HH24:MI:SS') FROM marts.fct_sales"
        ).fetchall()
        sales = {r[0]: r for r in rows}
        expected = set(truth["transaction_id"]) - bad_ids
        assert len(rows) == len(sales)
        assert set(sales) == expected

        # 3. every value equals the generator's ground truth
        categories = dict(
            db.execute(
                "SELECT s.transaction_id, p.category FROM marts.fct_sales s "
                "JOIN marts.dim_products p USING (product_id)"
            )
        )
        for t in truth[truth["transaction_id"].isin(expected)].itertuples():
            _, quantity, unit_price, total, date = sales[t.transaction_id]
            assert categories[t.transaction_id] == t.category
            assert quantity == t.quantity
            assert abs(float(unit_price) - t.unit_price) < 0.005
            assert abs(float(total) - t.total_amount) < 0.005
            assert date == t.transaction_date
