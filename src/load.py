"""
Raw loader: extracted CSV batches -> PostgreSQL `raw.transactions`
===================================================================

Loads the batch files written by src/ingestion/extract_from_api.py
(data/extracted/transactions_<timestamp>.csv) into the `raw` schema, untouched.

Design rules
  - Raw means raw: every source column is stored as TEXT, empty CSV fields become NULL,
    nothing is cleaned or dropped. Duplicates and malformed values are kept for Phase 2.
  - Idempotent: each file is recorded in raw.load_log (name + sha256). A file that was
    already loaded is skipped, so re-running never duplicates rows. If a loaded file's
    content has changed, the loader stops with an error instead of silently skipping it.
  - All-or-nothing per file: log row + data rows are written in one transaction.
  - Lineage: every row gets batch_id, source_row_number and ingested_at.

Usage (Postgres up and sql/001_raw_schema.sql applied; see README / docker-compose.yml):

    python src/load.py                       # load every new transactions_*.csv
    python src/load.py --file path/to/x.csv  # load one specific file
    python src/load.py --init-schema         # apply sql/001_raw_schema.sql first (safe to repeat)

Connection settings come from environment variables (or a .env file):
POSTGRES_HOST, POSTGRES_PORT, POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD.
"""

import argparse
import csv
import hashlib
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

import storage

try:  # optional: read a local .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

logger = logging.getLogger("load")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("DE_DATA_DIR", PROJECT_ROOT / "data"))
EXTRACTED_DIR = DATA_DIR / "extracted"
SCHEMA_SQL = PROJECT_ROOT / "sql" / "001_raw_schema.sql"
FILE_PATTERN = "transactions_*.csv"
SOURCE_NAME = "transactions"

# Source columns, in the order they are stored in raw.transactions.
SOURCE_COLUMNS = [
    "transaction_id",
    "transaction_date",
    "updated_at",
    "order_status",
    "sales_channel",
    "store_id",
    "payment_method",
    "customer_id",
    "customer_name",
    "customer_email",
    "customer_segment",
    "region",
    "product_id",
    "product_name",
    "category",
    "brand",
    "unit_price",
    "quantity",
    "discount_pct",
    "shipping_cost",
    "total_amount",
]


@dataclass
class LoadResult:
    file_name: str
    status: str  # "loaded" | "skipped"
    rows: int = 0


def get_connection_string() -> str:
    return (
        f"host={os.environ.get('POSTGRES_HOST', 'localhost')} "
        f"port={os.environ.get('POSTGRES_PORT', '5432')} "
        f"dbname={os.environ.get('POSTGRES_DB', 'retail')} "
        f"user={os.environ.get('POSTGRES_USER', 'de_user')} "
        f"password={os.environ.get('POSTGRES_PASSWORD', 'de_password')} "
        "client_encoding=utf8"  # text always comes back as str, whatever the server default
    )


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def init_schema(conn: psycopg.Connection) -> None:
    logger.info("Applying %s", SCHEMA_SQL)
    with conn.transaction():
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))


def load_file(conn: psycopg.Connection, path: Path) -> LoadResult:
    """Load one CSV batch into raw.transactions. Idempotent per file."""
    file_name = path.name
    file_hash = sha256_of(path)

    with conn.transaction():
        # Claim the file. ON CONFLICT means a second run (or a concurrent one) gets no row back.
        row = conn.execute(
            """
            INSERT INTO raw.load_log (file_name, file_sha256, row_count)
            VALUES (%s, %s, 0)
            ON CONFLICT (file_name) DO NOTHING
            RETURNING batch_id
            """,
            (file_name, file_hash),
        ).fetchone()

        if row is None:
            previous = conn.execute(
                "SELECT file_sha256 FROM raw.load_log WHERE file_name = %s", (file_name,)
            ).fetchone()
            if previous and previous[0] != file_hash:
                raise RuntimeError(
                    f"{file_name} was already loaded but its content has changed "
                    f"(sha256 {previous[0][:12]}... -> {file_hash[:12]}...). "
                    "Batch files are append-only; refusing to continue."
                )
            logger.info("Skipping %s (already loaded)", file_name)
            return LoadResult(file_name, "skipped")

        batch_id = row[0]
        row_count = _copy_rows(conn, path, batch_id)
        conn.execute(
            "UPDATE raw.load_log SET row_count = %s WHERE batch_id = %s", (row_count, batch_id)
        )
        advance_watermark(conn, batch_id)

    logger.info("Loaded %s -> batch_id=%s, %d rows", file_name, batch_id, row_count)
    return LoadResult(file_name, "loaded", row_count)


def advance_watermark(conn: psycopg.Connection, batch_id: int) -> None:
    """Move the bookmark to the newest valid updated_at in this batch (never backwards)."""
    conn.execute(
        """
        INSERT INTO raw.watermark (source_name, last_watermark)
        SELECT %s, max(updated_at::timestamp)
        FROM raw.transactions
        WHERE batch_id = %s
          AND updated_at ~ '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]) [0-9:]{8}$'
        HAVING max(updated_at::timestamp) IS NOT NULL
        ON CONFLICT (source_name) DO UPDATE
            SET last_watermark = GREATEST(raw.watermark.last_watermark, EXCLUDED.last_watermark),
                updated_at = now()
        """,
        (SOURCE_NAME, batch_id),
    )


def _copy_rows(conn: psycopg.Connection, path: Path, batch_id: int) -> int:
    columns = ["batch_id", "source_row_number", *SOURCE_COLUMNS]
    copy_sql = f"COPY raw.transactions ({', '.join(columns)}) FROM STDIN"
    count = 0

    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []

        unknown = [c for c in header if c not in SOURCE_COLUMNS]
        if unknown:
            raise ValueError(
                f"{path.name}: unexpected columns {unknown}. The source schema changed; "
                "update sql/001_raw_schema.sql and SOURCE_COLUMNS deliberately."
            )
        missing = [c for c in SOURCE_COLUMNS if c not in header]
        if missing:
            logger.warning("%s: columns absent from file, will be NULL: %s", path.name, missing)

        with conn.cursor() as cur, cur.copy(copy_sql) as copy:
            for count, record in enumerate(reader, start=1):
                values = [(record.get(c) or None) for c in SOURCE_COLUMNS]  # "" -> NULL
                copy.write_row([batch_id, count, *values])

    return count


def find_files(directory: Path) -> list[Path]:
    # Timestamped names sort chronologically.
    return sorted(directory.glob(FILE_PATTERN))


def load_from_s3(
    conn: psycopg.Connection, client, bucket: str, cache_dir: Path
) -> list[LoadResult]:
    """Load every CSV batch in the S3 landing zone that raw.load_log does not know yet.

    Batches already loaded are skipped WITHOUT downloading (landed files are append-only,
    so their content cannot have changed). New ones are downloaded to cache_dir, then loaded
    with load_file (same all-or-nothing transaction as before).
    """
    all_keys = storage.list_keys(client, bucket, storage.LANDING_PREFIX)
    keys = [k for k in all_keys if k.endswith(".csv")]
    already = {r[0] for r in conn.execute("SELECT file_name FROM raw.load_log").fetchall()}
    results: list[LoadResult] = []
    for key in keys:  # timestamped names sort chronologically
        name = key.rsplit("/", 1)[-1]
        if not Path(name).match(FILE_PATTERN):
            continue
        if name in already:
            logger.info("Skipping %s (already loaded)", name)
            results.append(LoadResult(name, "skipped"))
            continue
        local = storage.download_file(client, bucket, key, cache_dir / name)
        results.append(load_file(conn, local))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load extracted CSV batches into PostgreSQL raw.")
    parser.add_argument("--file", type=Path, help="Load just this file.")
    parser.add_argument("--dir", type=Path, default=EXTRACTED_DIR, help="Folder of batch files.")
    parser.add_argument(
        "--source",
        choices=["s3", "local"],
        help="Where batches come from. Default: s3 if S3_BUCKET is set, otherwise local.",
    )
    parser.add_argument(
        "--init-schema", action="store_true", help="Apply sql/001_raw_schema.sql before loading."
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    source = args.source or ("s3" if storage.is_configured() else "local")
    if args.file:
        source = "local"  # --file always means one file on disk
    files: list[Path] = []
    if source == "local":
        files = [args.file] if args.file else find_files(args.dir)
        if not files:
            logger.warning(
                "No %s files found in %s. Run the extractor first.", FILE_PATTERN, args.dir
            )
            return 0

    try:
        with psycopg.connect(get_connection_string()) as conn:
            if args.init_schema:
                init_schema(conn)
            if source == "s3":
                client, bucket = storage.get_client(), storage.get_bucket()
                storage.check_bucket(client, bucket)
                logger.info("Reading batches from s3://%s/%s", bucket, storage.LANDING_PREFIX)
                results = load_from_s3(conn, client, bucket, DATA_DIR / "downloaded")
                if not results:
                    logger.warning("No batch files in the landing zone. Run the extractor first.")
                    return 0
            else:
                results = [load_file(conn, p) for p in files]
    except psycopg.OperationalError as e:
        logger.error("Could not connect to PostgreSQL: %s", str(e).strip())
        logger.error("Is it running? Try: docker compose up -d")
        return 1
    except (RuntimeError, ValueError, storage.StorageError) as e:
        logger.error("%s", e)
        return 1

    loaded = [r for r in results if r.status == "loaded"]
    logger.info(
        "Done: %d file(s) loaded (%d rows), %d skipped.",
        len(loaded),
        sum(r.rows for r in loaded),
        len(results) - len(loaded),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
