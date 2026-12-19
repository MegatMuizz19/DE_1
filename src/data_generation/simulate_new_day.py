"""
Simulate "a new day of data" in the source system
=================================================

Edits data/raw/transactions.json (the file the mock API serves) the way a real source
changes between two extractions:

  - NEW_ROWS brand-new transactions appear (copied from the ground-truth file with new ids)
  - STATUS_CHANGES old, healthy transactions change order_status (e.g. pending -> completed)
  - 1 old, healthy transaction is "corrupted" by an update (negative quantity), to prove the
    pipeline keeps the broken newest version out of clean instead of reusing the old good one

Every new or changed row gets updated_at = 09:00 on the given simulated day (2026-01-<day>),
so an incremental extraction (since = the watermark) picks up exactly these rows.

Run (from the project root, any number of times with increasing --day):

    python src/data_generation/simulate_new_day.py --day 1
    python src/data_generation/simulate_new_day.py --day 2
"""

import argparse
import json
import os
import random
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(os.environ.get("DE_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
RAW_DIR = DATA_DIR / "raw"
SOURCE_PATH = RAW_DIR / "transactions.json"  # what the mock API serves
TRUTH_PATH = RAW_DIR / "transactions_clean.json"  # generator ground truth
LOG_PATH = RAW_DIR / "new_day_log.json"  # which ids each simulated day touched

NEW_ROWS = 30
STATUS_CHANGES = 20
STATUSES = ["completed", "returned", "cancelled", "pending"]
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def simulate_day(source: list[dict], truth: list[dict], day: int, seed: int = 0) -> dict:
    """Change `source` in place. Returns {"new": [...ids], "changed": [...], "corrupted": id}."""
    rng = random.Random(seed + day)
    when = datetime(2026, 1, day, 9, 0, 0).strftime(TIME_FORMAT)

    if any(r.get("updated_at", "") >= when for r in source):
        raise ValueError(f"Day {day} (or a later one) was already simulated. Use a higher --day.")

    truth_by_id = {t["transaction_id"]: t for t in truth}
    # "healthy" = this row is identical to the ground truth, so we know it passes every rule
    healthy = [r for r in source if truth_by_id.get(r["transaction_id"]) == r]
    healthy_ids = [r["transaction_id"] for r in healthy]

    changed_ids = rng.sample(healthy_ids, STATUS_CHANGES + 1)
    by_id = {r["transaction_id"]: r for r in source}  # first copy of each id

    for txn_id in changed_ids[:STATUS_CHANGES]:
        row = by_id[txn_id]
        row["order_status"] = rng.choice([s for s in STATUSES if s != row["order_status"]])
        row["updated_at"] = when

    corrupted_id = changed_ids[STATUS_CHANGES]
    by_id[corrupted_id]["quantity"] = -abs(by_id[corrupted_id]["quantity"])
    by_id[corrupted_id]["updated_at"] = when

    next_number = max(int(r["transaction_id"][1:]) for r in source) + 1
    new_ids = []
    for template in rng.sample(truth, NEW_ROWS):
        row = dict(template)
        row["transaction_id"] = f"T{next_number:06d}"
        row["transaction_date"] = when
        row["updated_at"] = when
        source.append(row)
        new_ids.append(row["transaction_id"])
        next_number += 1

    return {
        "day": day,
        "updated_at": when,
        "new": new_ids,
        "changed": changed_ids[:STATUS_CHANGES],
        "corrupted": corrupted_id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate a new day of source data.")
    parser.add_argument("--day", type=int, required=True, help="Simulated day, 1-28.")
    args = parser.parse_args()

    source = json.loads(SOURCE_PATH.read_text(encoding="utf-8"))
    truth = json.loads(TRUTH_PATH.read_text(encoding="utf-8"))
    summary = simulate_day(source, truth, args.day)

    SOURCE_PATH.write_text(json.dumps(source, indent=2), encoding="utf-8")
    log = json.loads(LOG_PATH.read_text()) if LOG_PATH.exists() else []
    LOG_PATH.write_text(json.dumps([*log, summary], indent=2), encoding="utf-8")
    print(
        f"Day {args.day}: {len(summary['new'])} new rows, {len(summary['changed'])} status "
        f"changes, 1 corrupted update ({summary['corrupted']}). "
        f"updated_at = {summary['updated_at']}"
    )


if __name__ == "__main__":
    main()
