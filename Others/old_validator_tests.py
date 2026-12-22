"""Tests for src/validate.py.

They need a reachable PostgreSQL (docker compose up -d); otherwise they are skipped.
They never touch your real database: a throwaway database called retail_test is created
for the run and dropped afterwards.
"""

import csv
import random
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
import validate  # noqa: E402

TEST_DB = "retail_test"
SQL_FILES = [
    "001_raw_schema.sql",
    "002_quality_schema.sql",
    "003_ref_schema.sql",
    "004_clean_schema.sql",
]
PRODUCTS = [
    ("P0001", "Widget", "Electronics", "Acme", "10.00"),
    ("P0002", "Pan Set", "Home & Kitchen", "Acme", "20.00"),
]


def insert_products(conn, rows) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ref.products (product_id, product_name, category, brand, unit_price) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            rows,
        )


@pytest.fixture(scope="module")
def scratch_database():
    """Create an empty retail_test database with every schema applied; drop it afterwards."""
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
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_DB", TEST_DB)  # load.py and validate.py now use the test database
        with psycopg.connect(load.get_connection_string(), autocommit=True) as c:
            for name in SQL_FILES:
                c.execute((ROOT / "sql" / name).read_text(encoding="utf-8"))
        yield
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.close()


@pytest.fixture()
def db(scratch_database):
    """A connection to the test database, emptied before each test, with 2 products loaded."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_DB", TEST_DB)
        conn = psycopg.connect(load.get_connection_string(), autocommit=True)
        conn.execute(
            "TRUNCATE raw.load_log, raw.transactions, quality.quarantine, "
            "quality.check_results, clean.transactions, ref.products RESTART IDENTITY CASCADE"
        )
        insert_products(conn, PRODUCTS)
        yield conn
        conn.close()


def good_row(txn_id: str = "T1", **overrides) -> dict:
    """A row that passes every rule. 10.00 x 2 x (1 - 10%) + 5.00 shipping = 23.00."""
    base = {
        "transaction_id": txn_id,
        "transaction_date": "2025-03-01 10:30:00",
        "order_status": "completed",
        "sales_channel": "online",
        "store_id": "",
        "payment_method": "credit_card",
        "customer_id": "C00001",
        "customer_name": "Ann Lee",
        "customer_email": "ann.lee1@example.com",
        "customer_segment": "regular",
        "region": "North",
        "product_id": "P0001",
        "product_name": "Widget",
        "category": "Electronics",
        "brand": "Acme",
        "unit_price": "10.00",
        "quantity": "2",
        "discount_pct": "10",
        "shipping_cost": "5.00",
        "total_amount": "23.00",
    }
    base.update(overrides)
    return base


def load_rows(rows: list[dict], tmp_path: Path, name: str = "transactions_pytest_a.csv") -> None:
    path = tmp_path / name
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=load.SOURCE_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with psycopg.connect(load.get_connection_string()) as conn:
        load.load_file(conn, path)


def rules_hit(db, txn_id: str) -> set[str]:
    rows = db.execute(
        "SELECT rule_name FROM quality.quarantine WHERE transaction_id = %s", (txn_id,)
    ).fetchall()
    return {r[0] for r in rows}


def test_good_row_reaches_clean_with_real_types(db, tmp_path):
    load_rows([good_row()], tmp_path)
    validate.main()
    assert db.execute("SELECT count(*) FROM quality.quarantine").fetchone()[0] == 0
    row = db.execute(
        "SELECT transaction_date::text, quantity, total_amount::text FROM clean.transactions"
    ).fetchone()
    assert row == ("2025-03-01 10:30:00", 2, "23.00")


@pytest.mark.parametrize(
    ("rule", "overrides"),
    [
        ("missing_customer_id", {"customer_id": ""}),
        ("negative_quantity", {"quantity": "-2"}),
        ("null_price", {"unit_price": ""}),
        ("invalid_discount", {"discount_pct": "101"}),
        ("unknown_region", {"region": "XX"}),
        ("invalid_email", {"customer_email": "ann.lee1.example.com"}),
        ("total_amount_mismatch", {"total_amount": "1.00"}),
        ("malformed_date", {"transaction_date": "05-22-2025 22:59"}),
        ("malformed_date", {"transaction_date": "2025-02-30 10:00:00"}),  # day 30 in February
        ("malformed_date", {"transaction_date": "2025-02-29 10:00:00"}),  # 2025 is not a leap year
        ("malformed_date", {"transaction_date": "2025-04-31 10:00:00"}),  # April has 30 days
        ("invalid_product_id", {"product_id": "P9999"}),
        ("unknown_category", {"category": "Furniture"}),
    ],
)
def test_each_rule_quarantines_exactly_its_row(db, tmp_path, rule, overrides):
    load_rows([good_row("T1"), good_row("T2", **overrides)], tmp_path)
    validate.main()
    assert rules_hit(db, "T2") == {rule}  # flagged by this rule only
    assert rules_hit(db, "T1") == set()  # the good row is untouched
    clean_ids = [r[0] for r in db.execute("SELECT transaction_id FROM clean.transactions")]
    assert clean_ids == ["T1"]  # and only the good row reached clean


def test_leap_day_in_a_leap_year_is_accepted(db, tmp_path):
    load_rows([good_row("T1", transaction_date="2024-02-29 10:00:00")], tmp_path)
    validate.main()
    assert rules_hit(db, "T1") == set()
    assert db.execute("SELECT count(*) FROM clean.transactions").fetchone()[0] == 1


def test_row_with_two_problems_is_flagged_twice(db, tmp_path):
    load_rows([good_row("T1", customer_id="", region="XX")], tmp_path)
    validate.main()
    assert rules_hit(db, "T1") == {"missing_customer_id", "unknown_region"}


def test_category_casing_is_fixed_not_rejected(db, tmp_path):
    load_rows([good_row("T1", category="  ELECTRONICS ")], tmp_path)
    validate.main()
    assert rules_hit(db, "T1") == set()
    assert db.execute("SELECT category FROM clean.transactions").fetchone()[0] == "Electronics"


def test_duplicates_are_reduced_to_one_clean_row(db, tmp_path):
    load_rows([good_row("T1"), good_row("T1"), good_row("T2")], tmp_path)
    validate.main()
    assert db.execute("SELECT count(*) FROM raw.transactions").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM quality.quarantine").fetchone()[0] == 0
    clean_ids = sorted(r[0] for r in db.execute("SELECT transaction_id FROM clean.transactions"))
    assert clean_ids == ["T1", "T2"]


def test_newest_version_wins_even_from_an_older_batch(db, tmp_path):
    # The file loaded SECOND holds the OLDER version, so batch order alone would pick wrongly.
    new = good_row("T1", order_status="completed", updated_at="2025-04-02 09:00:00")
    old = good_row("T1", order_status="pending", updated_at="2025-04-01 09:00:00")
    load_rows([new], tmp_path, "transactions_pytest_a.csv")
    load_rows([old], tmp_path, "transactions_pytest_b.csv")
    validate.main()
    assert db.execute("SELECT order_status FROM clean.transactions").fetchone()[0] == "completed"


def test_bad_newest_version_keeps_the_transaction_out_of_clean(db, tmp_path):
    old = good_row("T1", updated_at="2025-04-01 09:00:00")
    new = good_row("T1", quantity="-2", updated_at="2025-04-02 09:00:00")
    load_rows([old], tmp_path, "transactions_pytest_a.csv")
    load_rows([new], tmp_path, "transactions_pytest_b.csv")
    validate.main()
    assert rules_hit(db, "T1") == {"negative_quantity"}
    assert db.execute("SELECT count(*) FROM clean.transactions").fetchone()[0] == 0


def test_running_twice_changes_nothing(db, tmp_path):
    load_rows([good_row("T1"), good_row("T2", region="XX")], tmp_path)
    validate.main()
    first = db.execute("SELECT count(*) FROM quality.quarantine").fetchone()[0]
    validate.main()
    assert db.execute("SELECT count(*) FROM quality.quarantine").fetchone()[0] == first == 1
    assert db.execute("SELECT count(*) FROM clean.transactions").fetchone()[0] == 1


def test_validator_matches_the_generators_answer_key(db, tmp_path):
    """Generate 5,000 dirty rows, run the validator, compare with defect_report.json."""
    random.seed(42)
    Faker.seed(42)
    truth = gen.generate_clean_transactions()
    dirty, report = gen.inject_defects(truth)

    products = truth.drop_duplicates("product_id")[
        ["product_id", "product_name", "category", "brand", "unit_price"]
    ]
    insert_products(db, [tuple(str(v) for v in r) for r in products.itertuples(index=False)])
    csv_path = tmp_path / "transactions_pytest_big.csv"
    dirty.to_csv(csv_path, index=False)
    with psycopg.connect(load.get_connection_string()) as conn:
        load.load_file(conn, csv_path)

    validate.main()

    # 1. every planted "reject" defect was quarantined by its own rule, and nothing extra
    reject_defects = [
        k for k in report if k not in ("inconsistent_category_casing", "duplicate_transaction_id")
    ]
    bad_ids: set[str] = set()
    for name in reject_defects:
        got = {
            r[0]
            for r in db.execute(
                "SELECT transaction_id FROM quality.quarantine WHERE rule_name = %s", (name,)
            )
        }
        want = set(report[name]["transaction_ids"])
        assert got == want, f"{name}: missed={sorted(want - got)} extra={sorted(got - want)}"
        bad_ids |= want

    # 2. clean holds exactly the good transactions, once each
    clean = {
        r[0]: r
        for r in db.execute(
            "SELECT transaction_id, category, quantity, unit_price, total_amount, "
            "to_char(transaction_date, 'YYYY-MM-DD HH24:MI:SS') FROM clean.transactions"
        )
    }
    expected = set(truth["transaction_id"]) - bad_ids
    assert set(clean) == expected

    # 3. and every value equals the generator's ground truth (casing fixed, types right)
    for t in truth[truth["transaction_id"].isin(expected)].itertuples():
        _, category, quantity, unit_price, total, date = clean[t.transaction_id]
        assert category == t.category
        assert quantity == t.quantity
        assert abs(float(unit_price) - t.unit_price) < 0.005
        assert abs(float(total) - t.total_amount) < 0.005
        assert date == t.transaction_date
