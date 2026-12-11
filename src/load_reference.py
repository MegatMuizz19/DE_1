"""
Reference loader: product master list -> ref.products
=====================================================

Fills ref.products with the list of real products. The source is the generator's
clean file (data/raw/transactions_clean.csv): every distinct product in it is one
valid product. (In a real company this list would come from the product system.)

Safe to re-run: products are inserted, or updated if they already exist.

Usage (Postgres up, sql/003_ref_schema.sql applied):

    python src/load_reference.py
"""

import csv
import logging
from pathlib import Path

import psycopg

from load import DATA_DIR, get_connection_string

logger = logging.getLogger("load_reference")

PRODUCTS_SOURCE = DATA_DIR / "raw" / "transactions_clean.csv"


def read_products(path: Path) -> dict[str, tuple]:
    """Return {product_id: (name, category, brand, unit_price)}, one entry per product."""
    products: dict[str, tuple] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            details = (row["product_name"], row["category"], row["brand"], row["unit_price"])
            known = products.setdefault(row["product_id"], details)
            if known != details:
                raise ValueError(f"{row['product_id']} has conflicting details in {path.name}")
    return products


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    products = read_products(PRODUCTS_SOURCE)
    logger.info("Read %d distinct products from %s", len(products), PRODUCTS_SOURCE.name)

    with psycopg.connect(get_connection_string()) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO ref.products
                        (product_id, product_name, category, brand, unit_price)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (product_id) DO UPDATE SET
                        product_name = EXCLUDED.product_name,
                        category     = EXCLUDED.category,
                        brand        = EXCLUDED.brand,
                        unit_price   = EXCLUDED.unit_price,
                        loaded_at    = now()
                    """,
                    [(pid, *details) for pid, details in products.items()],
                )
    logger.info("ref.products is up to date")


if __name__ == "__main__":
    main()
