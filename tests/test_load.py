"""Tests for src/load.py. They need a reachable PostgreSQL with sql/001_raw_schema.sql applied
(docker compose up -d); otherwise they are skipped."""

import csv
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import load  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "ingestion"))
import extract_from_api as extractor  # noqa: E402

TEST_PREFIX = "transactions_pytest_"
TEST_DB = "retail_test_load"


@pytest.fixture()
def conn(monkeypatch):
    """A connection to an empty, throwaway database, dropped after each test.

    These tests delete and change the watermark, so they must never touch the real database.
    """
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
    monkeypatch.setenv("POSTGRES_DB", TEST_DB)  # everything load.py does now goes here
    c = psycopg.connect(load.get_connection_string(), connect_timeout=3)
    load.init_schema(c)
    c.commit()
    yield c
    c.close()
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.close()


def write_csv(path: Path, rows: list[dict], columns=None) -> Path:
    columns = columns or load.SOURCE_COLUMNS
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    return path


def row(txn_id: str, **overrides) -> dict:
    base = {c: "" for c in load.SOURCE_COLUMNS}
    base.update(transaction_id=txn_id, transaction_date="2025-01-01 10:00:00", quantity="2")
    base.update(overrides)
    return base


def count_rows(conn, file_name: str) -> int:
    return conn.execute(
        "SELECT count(*) FROM raw.transactions t JOIN raw.load_log l USING (batch_id) "
        "WHERE l.file_name = %s",
        (file_name,),
    ).fetchone()[0]


def test_load_is_idempotent(conn, tmp_path):
    f = write_csv(tmp_path / f"{TEST_PREFIX}a.csv", [row("T1"), row("T2")])
    assert load.load_file(conn, f).status == "loaded"
    assert load.load_file(conn, f).status == "skipped"
    assert count_rows(conn, f.name) == 2


def test_raw_keeps_dirty_values_and_duplicates(conn, tmp_path):
    rows = [
        row("T1", transaction_date="31/13/2025", quantity="-3", unit_price=""),
        row("T1", customer_id=""),  # duplicate transaction_id must be kept
    ]
    f = write_csv(tmp_path / f"{TEST_PREFIX}b.csv", rows)
    assert load.load_file(conn, f).rows == 2
    stored = conn.execute(
        "SELECT transaction_date, quantity, unit_price FROM raw.transactions t "
        "JOIN raw.load_log l USING (batch_id) WHERE l.file_name = %s ORDER BY source_row_number",
        (f.name,),
    ).fetchall()
    # malformed date and negative qty are kept as text; empty string becomes NULL
    assert stored[0] == ("31/13/2025", "-3", None)


def test_changed_file_is_rejected(conn, tmp_path):
    f = write_csv(tmp_path / f"{TEST_PREFIX}c.csv", [row("T1")])
    load.load_file(conn, f)
    write_csv(f, [row("T1"), row("T2")])  # same name, different content
    with pytest.raises(RuntimeError, match="content has changed"):
        load.load_file(conn, f)


def test_unknown_column_fails_and_rolls_back(conn, tmp_path):
    f = write_csv(
        tmp_path / f"{TEST_PREFIX}d.csv",
        [{**row("T1"), "surprise": "x"}],
        columns=[*load.SOURCE_COLUMNS, "surprise"],
    )
    with pytest.raises(ValueError, match="unexpected columns"):
        load.load_file(conn, f)
    conn.rollback()
    logged = conn.execute(
        "SELECT count(*) FROM raw.load_log WHERE file_name = %s", (f.name,)
    ).fetchone()[0]
    assert logged == 0  # the failed file was not left half-registered


def test_sha256_changes_with_content(tmp_path):
    a = tmp_path / "a.csv"
    a.write_text("x")
    h1 = load.sha256_of(a)
    a.write_text("y")
    assert load.sha256_of(a) != h1


def test_watermark_moves_forward_and_never_back(conn, tmp_path):
    name = "transactions_pytest_wm"

    def newest():
        return conn.execute(
            "SELECT last_watermark::text FROM raw.watermark WHERE source_name = %s",
            (load.SOURCE_NAME,),
        ).fetchone()[0]

    conn.execute("DELETE FROM raw.watermark WHERE source_name = %s", (load.SOURCE_NAME,))
    new = write_csv(
        tmp_path / f"{name}_1.csv",
        [row("T1", updated_at="2025-06-01 08:00:00"), row("T2", updated_at="2025-06-02 09:30:00")],
    )
    load.load_file(conn, new)
    assert newest() == "2025-06-02 09:30:00"

    old = write_csv(tmp_path / f"{name}_2.csv", [row("T3", updated_at="2025-01-01 00:00:00")])
    load.load_file(conn, old)
    assert newest() == "2025-06-02 09:30:00"  # an older batch cannot pull it backwards
    conn.execute("DELETE FROM raw.watermark WHERE source_name = %s", (load.SOURCE_NAME,))


def test_extractor_reads_the_watermark_from_the_database(conn):
    conn.execute("DELETE FROM raw.watermark WHERE source_name = %s", (load.SOURCE_NAME,))
    assert extractor.load_watermark(conn) is None  # nothing loaded yet -> full pull

    conn.execute(
        "INSERT INTO raw.watermark (source_name, last_watermark) VALUES (%s, %s)",
        (load.SOURCE_NAME, "2025-06-02 09:30:00"),
    )
    assert extractor.load_watermark(conn) == "2025-06-02T09:30:00"  # the API's `since` format
    conn.execute("DELETE FROM raw.watermark WHERE source_name = %s", (load.SOURCE_NAME,))


# --- S3 landing zone (fake S3 via moto; needs Postgres like the tests above) -----------------


def test_load_from_s3_loads_new_batches_and_skips_known_ones(conn, tmp_path, monkeypatch):
    import boto3
    from moto import mock_aws

    import storage

    for name, value in [
        ("S3_ENDPOINT_URL", ""),
        ("S3_BUCKET", "test-landing"),
        ("S3_ACCESS_KEY", "testing"),
        ("S3_SECRET_KEY", "testing"),
    ]:
        monkeypatch.setenv(name, value)

    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-landing")
        client = storage.get_client()
        a = write_csv(tmp_path / f"{TEST_PREFIX}s3a.csv", [row("T1"), row("T2")])
        b = write_csv(tmp_path / f"{TEST_PREFIX}s3b.csv", [row("T3")])
        for f in (a, b):
            storage.upload_new_file(client, "test-landing", f, storage.landing_key(f.name))
        # a .json twin and a file outside the landing folder must be ignored
        (tmp_path / "x.json").write_text("[]")
        storage.upload_new_file(
            client,
            "test-landing",
            tmp_path / "x.json",
            storage.landing_key(f"{TEST_PREFIX}s3a.json"),
        )
        storage.upload_new_file(client, "test-landing", a, f"elsewhere/{TEST_PREFIX}zzz.csv")

        cache = tmp_path / "cache"
        first = load.load_from_s3(conn, client, "test-landing", cache)
        mine = [r for r in first if r.file_name.startswith(TEST_PREFIX)]
        assert [(r.file_name, r.status, r.rows) for r in mine] == [
            (f"{TEST_PREFIX}s3a.csv", "loaded", 2),
            (f"{TEST_PREFIX}s3b.csv", "loaded", 1),
        ]
        assert count_rows(conn, f"{TEST_PREFIX}s3a.csv") == 2

        # second run: nothing new, and nothing is downloaded again
        for f in cache.glob("*"):
            f.unlink()
        second = load.load_from_s3(conn, client, "test-landing", cache)
        assert {r.status for r in second} == {"skipped"}
        assert list(cache.glob("*")) == []
