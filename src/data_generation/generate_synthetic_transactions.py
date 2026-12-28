"""
Synthetic Retail Transactions Generator (v2 - richer schema)
=============================================================

Generates a "clean" ground-truth transactions dataset, then applies a
controlled defect-injection pass to produce data quality issues.

Schema (20 columns)
-------------------
Transaction : transaction_id, transaction_date, order_status, sales_channel,
              store_id, payment_method
Customer    : customer_id, customer_name, customer_email, customer_segment,
              region
Product     : product_id, product_name, category, brand
Money       : unit_price, quantity, discount_pct, shipping_cost, total_amount

Customer and product attributes are generated ONCE (like real dimension
tables) and then looked up per transaction, so the same customer always has
the same name/email/segment/region and the same product always has the same
name/category/brand/price. That consistency is what makes the later
star-schema (dim_customers, dim_products, fct_sales) phase meaningful.

Business rules baked into the clean data (your validation layer can check
these later):
    total_amount = round(unit_price * quantity * (1 - discount_pct/100) + shipping_cost, 2)
    discount_pct is between 0 and 100
    store_id is only populated when sales_channel == "in_store"
    shipping_cost is 0 for in_store sales
    region always matches the customer's home region

Designed sales patterns (put there on purpose, so the dashboard has something to find):
    - region: customers are unevenly spread (Central has the most, West the fewest)
    - category: some are bought more often than others (see the *_WEIGHTS below)
    - season: November and December are busier than the rest of the year

Injected defects (the "answer key" is written to defect_report.json):
    - missing customer_id            - negative quantity
    - duplicate transaction_id       - malformed date formats
    - invalid product_id             - null unit_price
    - unknown region                 - invalid customer_email
    - invalid discount_pct           - inconsistent category casing
    - total_amount mismatch

Run (from the project root): python src/data_generation/generate_synthetic_transactions.py
"""

import json
import os
import random
from datetime import datetime, timedelta
from pathlib import Path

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
NUM_STORES = 12

VALID_REGIONS = ["North", "South", "East", "West", "Central"]
# Same order as VALID_REGIONS: North, South, East, West, Central.
REGION_WEIGHTS = [0.25, 0.18, 0.12, 0.10, 0.35]
# How often each category is bought (how much it earns also depends on its prices).
CATEGORY_WEIGHTS = {
    "Electronics": 0.15,
    "Home & Kitchen": 0.15,
    "Clothing": 0.25,
    "Beauty": 0.15,
    "Sports": 0.10,
    "Grocery": 0.20,
}
# January to December; 1.0 is a normal month.
MONTH_WEIGHTS = [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.5, 1.8]
PAYMENT_METHODS = ["credit_card", "debit_card", "cash", "e_wallet"]
SALES_CHANNELS = ["online", "in_store", "mobile_app"]
CHANNEL_WEIGHTS = [0.45, 0.35, 0.20]
ORDER_STATUSES = ["completed", "returned", "cancelled", "pending"]
STATUS_WEIGHTS = [0.80, 0.08, 0.07, 0.05]
CUSTOMER_SEGMENTS = ["new", "regular", "premium"]
SEGMENT_WEIGHTS = [0.30, 0.55, 0.15]
DISCOUNT_OPTIONS = [0, 5, 10, 15, 20]
DISCOUNT_WEIGHTS = [0.55, 0.15, 0.15, 0.10, 0.05]

# category -> (nouns used to build product names, (min_price, max_price))
CATEGORIES = {
    "Electronics": (
        ["Headphones", "Charger", "Speaker", "Webcam", "Keyboard", "Mouse"],
        (15.0, 250.0),
    ),
    "Home & Kitchen": (
        ["Blender", "Pan Set", "Lamp", "Kettle", "Organizer", "Mug Set"],
        (8.0, 120.0),
    ),
    "Clothing": (["T-Shirt", "Jacket", "Jeans", "Hoodie", "Socks", "Cap"], (6.0, 90.0)),
    "Beauty": (["Moisturizer", "Shampoo", "Serum", "Lip Balm", "Face Mask"], (3.0, 60.0)),
    "Sports": (
        ["Yoga Mat", "Dumbbell Set", "Water Bottle", "Running Belt", "Jump Rope"],
        (5.0, 110.0),
    ),
    "Grocery": (["Coffee Beans", "Granola", "Olive Oil", "Tea Box", "Snack Pack"], (2.5, 30.0)),
}
BRANDS = [fake.company().split(",")[0] for _ in range(20)]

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
    "invalid_email": 0.015,
    "invalid_discount": 0.01,
    "inconsistent_category_casing": 0.02,
    "total_amount_mismatch": 0.01,
}

# Project layout: <root>/src/data_generation/<this file>  ->  output goes to <root>/data/raw
# Override with the DE_DATA_DIR environment variable if your layout differs.
DATA_DIR = Path(os.environ.get("DE_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
RAW_DIR = DATA_DIR / "raw"

CLEAN_CSV_PATH = RAW_DIR / "transactions_clean.csv"
CLEAN_JSON_PATH = RAW_DIR / "transactions_clean.json"
DIRTY_CSV_PATH = RAW_DIR / "transactions.csv"
DIRTY_JSON_PATH = RAW_DIR / "transactions.json"
DEFECT_REPORT_PATH = RAW_DIR / "defect_report.json"


# ---------------------------------------------------------------------------
# Step 1 — generate a clean ground-truth dataset
# ---------------------------------------------------------------------------


def generate_customers(n: int) -> list[dict]:
    """Customer 'dimension': one fixed set of attributes per customer."""
    customers = []
    for i in range(1, n + 1):
        name = fake.name()
        local_part = name.lower().replace(" ", ".").replace("'", "")
        customers.append(
            {
                "customer_id": f"C{str(i).zfill(5)}",
                "customer_name": name,
                "customer_email": f"{local_part}{i}@{fake.free_email_domain()}",
                "customer_segment": random.choices(CUSTOMER_SEGMENTS, SEGMENT_WEIGHTS)[0],
                "region": random.choices(VALID_REGIONS, REGION_WEIGHTS)[0],
            }
        )
    return customers


def generate_products(n: int) -> list[dict]:
    """Product 'dimension': one fixed set of attributes per product."""
    products = []
    for i in range(1, n + 1):
        category = random.choice(list(CATEGORIES))
        nouns, (low, high) = CATEGORIES[category]
        products.append(
            {
                "product_id": f"P{str(i).zfill(4)}",
                "product_name": f"{fake.word().title()} {random.choice(nouns)}",
                "category": category,
                "brand": random.choice(BRANDS),
                "unit_price": round(random.uniform(low, high), 2),
            }
        )
    return products


def random_sale_time() -> datetime:
    """A moment in 2025; busier months are picked more often."""
    month = random.choices(range(1, 13), MONTH_WEIGHTS)[0]
    start = datetime(2025, month, 1)
    end = datetime(2025 + month // 12, month % 12 + 1, 1)  # first day of the next month
    return start + timedelta(seconds=random.randrange(int((end - start).total_seconds())))


def generate_clean_transactions() -> pd.DataFrame:
    customers = generate_customers(NUM_CUSTOMERS)
    products = generate_products(NUM_PRODUCTS)
    store_ids = [f"S{str(i).zfill(3)}" for i in range(1, NUM_STORES + 1)]

    # Pick the category first (weighted), then any product in it.
    by_category = {c: [p for p in products if p["category"] == c] for c in CATEGORIES}
    category_names = [c for c in CATEGORIES if by_category[c]]
    category_weights = [CATEGORY_WEIGHTS[c] for c in category_names]

    rows = []
    for i in range(1, NUM_TRANSACTIONS + 1):
        customer = random.choice(customers)
        category = random.choices(category_names, category_weights)[0]
        product = random.choice(by_category[category])
        txn_date = random_sale_time()

        channel = random.choices(SALES_CHANNELS, CHANNEL_WEIGHTS)[0]
        is_in_store = channel == "in_store"
        quantity = random.randint(1, 10)
        discount_pct = random.choices(DISCOUNT_OPTIONS, DISCOUNT_WEIGHTS)[0]
        shipping_cost = 0.0 if is_in_store else round(random.choice([0.0, 2.99, 4.99, 7.99]), 2)
        total_amount = round(
            product["unit_price"] * quantity * (1 - discount_pct / 100) + shipping_cost, 2
        )

        rows.append(
            {
                "transaction_id": f"T{str(i).zfill(6)}",
                "transaction_date": txn_date.strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": txn_date.strftime("%Y-%m-%d %H:%M:%S"),
                "customer_id": customer["customer_id"],
                "customer_name": customer["customer_name"],
                "customer_email": customer["customer_email"],
                "customer_segment": customer["customer_segment"],
                "product_id": product["product_id"],
                "product_name": product["product_name"],
                "category": product["category"],
                "brand": product["brand"],
                "unit_price": product["unit_price"],
                "quantity": quantity,
                "discount_pct": discount_pct,
                "shipping_cost": shipping_cost,
                "total_amount": total_amount,
                "payment_method": random.choice(PAYMENT_METHODS),
                "sales_channel": channel,
                "store_id": random.choice(store_ids) if is_in_store else None,
                "order_status": random.choices(ORDER_STATUSES, STATUS_WEIGHTS)[0],
                "region": customer["region"],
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


def break_email(email: str) -> str:
    """Return an invalid variant of an email address."""
    local, _, domain = str(email).partition("@")
    return random.choice(
        [
            f"{local}{domain}",  # missing @
            f"{local}@",  # missing domain
            f"{local}@@{domain}",  # double @
            f"{local}@{domain.split('.')[0]}",  # missing TLD
        ]
    )


def inject_defects(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    df = df.copy()
    used_indices: set[int] = set()
    report = {}

    def record(name: str, idx: list[int]) -> None:
        used_indices.update(idx)
        report[name] = {
            "count": len(idx),
            "transaction_ids": df.loc[idx, "transaction_id"].tolist(),
        }

    # 1. Missing customer_id
    idx = pick_defect_indices(df, DEFECT_RATES["missing_customer_id"], used_indices)
    df.loc[idx, "customer_id"] = None
    record("missing_customer_id", idx)

    # 2. Invalid product_id (references a product that doesn't exist)
    idx = pick_defect_indices(df, DEFECT_RATES["invalid_product_id"], used_indices)
    df.loc[idx, "product_id"] = ["P9" + str(random.randint(900, 999)) for _ in idx]
    record("invalid_product_id", idx)

    # 3. Negative quantity
    idx = pick_defect_indices(df, DEFECT_RATES["negative_quantity"], used_indices)
    df.loc[idx, "quantity"] = df.loc[idx, "quantity"].apply(lambda q: -abs(q))
    record("negative_quantity", idx)

    # 4. Malformed date format (valid date, wrong/inconsistent string format)
    idx = pick_defect_indices(df, DEFECT_RATES["malformed_date"], used_indices)
    malformed_formats = ["%d/%m/%Y", "%m-%d-%Y %H:%M", "%Y%m%d"]
    for i in idx:
        original = datetime.strptime(str(df.at[i, "transaction_date"]), "%Y-%m-%d %H:%M:%S")  # type: ignore[arg-type]
        fmt = random.choice(malformed_formats)
        df.at[i, "transaction_date"] = original.strftime(fmt)
    record("malformed_date", idx)

    # 5. Null unit_price
    idx = pick_defect_indices(df, DEFECT_RATES["null_price"], used_indices)
    df.loc[idx, "unit_price"] = None
    record("null_price", idx)

    # 6. Unknown region (value outside the valid region set)
    idx = pick_defect_indices(df, DEFECT_RATES["unknown_region"], used_indices)
    df.loc[idx, "region"] = [random.choice(["Unknown", "N/A", "", "XX"]) for _ in idx]
    record("unknown_region", idx)

    # 7. Invalid customer_email
    idx = pick_defect_indices(df, DEFECT_RATES["invalid_email"], used_indices)
    df.loc[idx, "customer_email"] = df.loc[idx, "customer_email"].apply(break_email)
    record("invalid_email", idx)

    # 8. Invalid discount_pct (negative or above 100)
    idx = pick_defect_indices(df, DEFECT_RATES["invalid_discount"], used_indices)
    df.loc[idx, "discount_pct"] = [random.choice([-10, -5, 105, 150]) for _ in idx]
    record("invalid_discount", idx)

    # 9. Inconsistent category casing (same category, different spelling)
    idx = pick_defect_indices(df, DEFECT_RATES["inconsistent_category_casing"], used_indices)
    df.loc[idx, "category"] = df.loc[idx, "category"].apply(
        lambda c: random.choice([str(c).upper(), str(c).lower(), f" {c} "])
    )
    record("inconsistent_category_casing", idx)

    # 10. total_amount doesn't match unit_price * quantity * discount + shipping
    idx = pick_defect_indices(df, DEFECT_RATES["total_amount_mismatch"], used_indices)
    df.loc[idx, "total_amount"] = df.loc[idx, "total_amount"].apply(
        lambda t: round(float(t) * random.uniform(0.5, 0.9), 2)
    )
    record("total_amount_mismatch", idx)

    # 11. Duplicate transaction_id — NOT excluded from other defects, since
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


def save_csv_and_json(df: pd.DataFrame, csv_path: Path, json_path: Path) -> None:
    """
    Save a DataFrame as both CSV and JSON.

    JSON is written as a list of records (orient="records") since that's
    the shape you'd realistically get back from an API too — each
    transaction as its own object, matching the format you'll use later
    when comparing CSV/JSON/API ingestion paths against the same data.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_path, index=False)
    print(f"Saved -> {csv_path} ({len(df)} rows)")

    # date_format="iso" keeps dates as readable strings instead of epoch ms
    df.to_json(json_path, orient="records", indent=2, date_format="iso")
    print(f"Saved -> {json_path} ({len(df)} rows)")


def main():
    print(f"Generating {NUM_TRANSACTIONS} clean transactions...")
    clean_df = generate_clean_transactions()
    save_csv_and_json(clean_df, CLEAN_CSV_PATH, CLEAN_JSON_PATH)
    print(f"Columns ({len(clean_df.columns)}): {', '.join(clean_df.columns)}")

    print("\nInjecting defects...")
    dirty_df, report = inject_defects(clean_df)
    save_csv_and_json(dirty_df, DIRTY_CSV_PATH, DIRTY_JSON_PATH)

    with open(DEFECT_REPORT_PATH, "w") as f:
        json.dump(report, f, indent=2)
    print(f"Saved defect report (answer key) -> {DEFECT_REPORT_PATH}")

    print("\nDefect summary:")
    for defect_type, info in report.items():
        print(f"  {defect_type:<30} {info['count']} rows")


if __name__ == "__main__":
    main()
