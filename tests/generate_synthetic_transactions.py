"""
Synthetic Retail Transactions Generator
========================================

Generates a "clean" ground-truth transactions dataset, then applies a
controlled defect-injection pass to produce the specific data quality
issues called out in the project blueprint:

    - missing customer_id
    - duplicate transaction_id
    - invalid product_id
    - negative quantity
    - malformed date formats
    - null unit_price
    - unknown region

Because defects are injected deliberately (not incidentally), you know
the exact ground truth: how many rows are affected, and why. That's what
lets you validate your data-quality checks later against known answers,
instead of guessing whether your validation logic actually caught
everything.

Output: writes both the clean and dirty versions, plus a JSON report of
exactly which rows were corrupted and how (your "answer key").

Run: python generate_synthetic_transactions.py
"""

import json
import random
from datetime import datetime, timedelta

import pandas as pd
from faker import Faker

fake = Faker()
Faker.seed(42)
random.seed(42)

# ---------------------------------------------------------------------------
# Config — tune these to change dataset size / defect rates
# ---------------------------------------------------------------------------

NUM_TRANSACTIONS = 5000
NUM_CUSTOMERS = 800
NUM_PRODUCTS = 150

VALID_REGIONS = ["North", "South", "East", "West", "Central"]
PAYMENT_METHODS = ["credit_card", "debit_card", "cash", "e_wallet"]

# Defect rates (as a fraction of total rows). Kept explicit and separate
# so you can dial individual issues up/down independently.
DEFECT_RATES = {
    "missing_customer_id": 0.02,
    "duplicate_transaction_id": 0.01,
    "invalid_product_id": 0.015,
    "negative_quantity": 0.01,
    "malformed_date": 0.015,
    "null_price": 0.01,
    "unknown_region": 0.01,
}

CLEAN_CSV_PATH = "transactions_clean.csv"
CLEAN_JSON_PATH = "transactions_clean.json"
DIRTY_CSV_PATH = "transactions.csv"
DIRTY_JSON_PATH = "transactions.json"
DEFECT_REPORT_PATH = "defect_report.json"


# ---------------------------------------------------------------------------
# Step 1 — generate a clean ground-truth dataset
# ---------------------------------------------------------------------------


def generate_customers(n: int) -> list[str]:
    return [f"C{str(i).zfill(5)}" for i in range(1, n + 1)]


def generate_products(n: int) -> list[dict]:
    products = []
    for i in range(1, n + 1):
        products.append(
            {
                "product_id": f"P{str(i).zfill(4)}",
                "unit_price": round(random.uniform(2.5, 250.0), 2),
            }
        )
    return products


def generate_clean_transactions() -> pd.DataFrame:
    customer_ids = generate_customers(NUM_CUSTOMERS)
    products = generate_products(NUM_PRODUCTS)

    start_date = datetime(2025, 1, 1)
    end_date = datetime(2025, 12, 31)

    rows = []
    for i in range(1, NUM_TRANSACTIONS + 1):
        product = random.choice(products)
        txn_date = fake.date_time_between(start_date=start_date, end_date=end_date)

        rows.append(
            {
                "transaction_id": f"T{str(i).zfill(6)}",
                "transaction_date": txn_date.strftime("%Y-%m-%d %H:%M:%S"),
                "customer_id": random.choice(customer_ids),
                "product_id": product["product_id"],
                "unit_price": product["unit_price"],
                "quantity": random.randint(1, 10),
                "payment_method": random.choice(PAYMENT_METHODS),
                "region": random.choice(VALID_REGIONS),
            }
        )

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Step 2 — controlled defect injection
# ---------------------------------------------------------------------------


def pick_defect_indices(
    df: pd.DataFrame, rate: float, exclude: set[int] | None = None
) -> list[int]:
    """
    Randomly select row indices to corrupt, avoiding indices already used
    by another defect type (so each row generally carries one issue,
    making it clearer which defect caused which validation failure).
    """
    exclude = exclude or set()
    candidates = [i for i in df.index if i not in exclude]
    n = max(1, int(len(df) * rate))
    return random.sample(candidates, min(n, len(candidates)))


def inject_defects(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    df = df.copy()
    used_indices: set[int] = set()
    report = {}

    # 1. Missing customer_id
    idx = pick_defect_indices(df, DEFECT_RATES["missing_customer_id"], used_indices)
    df.loc[idx, "customer_id"] = None
    used_indices.update(idx)
    report["missing_customer_id"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 2. Invalid product_id (references a product that doesn't exist)
    idx = pick_defect_indices(df, DEFECT_RATES["invalid_product_id"], used_indices)
    df.loc[idx, "product_id"] = ["P9" + str(random.randint(900, 999)) for _ in idx]
    used_indices.update(idx)
    report["invalid_product_id"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 3. Negative quantity
    idx = pick_defect_indices(df, DEFECT_RATES["negative_quantity"], used_indices)
    df.loc[idx, "quantity"] = df.loc[idx, "quantity"].apply(lambda q: -abs(q))
    used_indices.update(idx)
    report["negative_quantity"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 4. Malformed date format (valid date, wrong/inconsistent string format)
    idx = pick_defect_indices(df, DEFECT_RATES["malformed_date"], used_indices)
    malformed_formats = ["%d/%m/%Y", "%m-%d-%Y %H:%M", "%Y%m%d"]
    for i in idx:
        original = datetime.strptime(str(df.at[i, "transaction_date"]), "%Y-%m-%d %H:%M:%S")  # type: ignore[arg-type]
        fmt = random.choice(malformed_formats)
        df.at[i, "transaction_date"] = original.strftime(fmt)
    used_indices.update(idx)
    report["malformed_date"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 5. Null unit_price
    idx = pick_defect_indices(df, DEFECT_RATES["null_price"], used_indices)
    df.loc[idx, "unit_price"] = None
    used_indices.update(idx)
    report["null_price"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 6. Unknown region (value outside the valid region set)
    idx = pick_defect_indices(df, DEFECT_RATES["unknown_region"], used_indices)
    df.loc[idx, "region"] = random.choice(["Unknown", "N/A", "", "XX"])
    used_indices.update(idx)
    report["unknown_region"] = {
        "count": len(idx),
        "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
    }

    # 7. Duplicate transaction_id — NOT excluded from other defects, since
    # duplicating existing rows is additive (appends rows) rather than
    # mutating existing ones.
    dup_source_idx = random.sample(
        list(df.index), max(1, int(len(df) * DEFECT_RATES["duplicate_transaction_id"]))
    )
    duplicate_rows = df.loc[dup_source_idx].copy()
    df = pd.concat([df, duplicate_rows], ignore_index=True)
    report["duplicate_transaction_id"] = {
        "count": len(duplicate_rows),
        "transaction_ids": duplicate_rows["transaction_id"].tolist(),
    }

    # Shuffle so duplicates/defects aren't suspiciously clustered at the end
    df = df.sample(frac=1, random_state=42).reset_index(drop=True)

    return df, report


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def save_csv_and_json(df: pd.DataFrame, csv_path: str, json_path: str) -> None:
    """
    Save a DataFrame as both CSV and JSON.

    JSON is written as a list of records (orient="records") since that's
    the shape you'd realistically get back from an API too — each
    transaction as its own object, matching the format you'll use later
    when comparing CSV/JSON/API ingestion paths against the same data.
    """
    df.to_csv(csv_path, index=False)
    print(f"Saved -> {csv_path} ({len(df)} rows)")

    # date_format="iso" keeps dates as readable strings instead of epoch ms
    df.to_json(json_path, orient="records", indent=2, date_format="iso")
    print(f"Saved -> {json_path} ({len(df)} rows)")


def main():
    print(f"Generating {NUM_TRANSACTIONS} clean transactions...")
    clean_df = generate_clean_transactions()
    save_csv_and_json(clean_df, CLEAN_CSV_PATH, CLEAN_JSON_PATH)

    print("\nInjecting defects...")
    dirty_df, report = inject_defects(clean_df)
    save_csv_and_json(dirty_df, DIRTY_CSV_PATH, DIRTY_JSON_PATH)

    with open(DEFECT_REPORT_PATH, "w") as f:
        json.dump(report, f, indent=2)
    print(f"Saved defect report (answer key) -> {DEFECT_REPORT_PATH}")

    print("\nDefect summary:")
    for defect_type, info in report.items():
        print(f"  {defect_type:<26} {info['count']} rows")


if __name__ == "__main__":
    main()
