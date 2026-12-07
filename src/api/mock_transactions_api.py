"""
Mock Transactions API
======================

Serves your synthetic transactions dataset (transactions.json, produced by
generate_synthetic_transactions.py) over HTTP, so you can practice
API-based extraction against data you fully control.

Endpoints:
    GET /transactions
        Returns a page of transactions. Supports:
        - since:   ISO datetime string. Only returns transactions with
                   transaction_date > since (this is your watermark /
                   incremental-extraction mechanism).
        - limit:   page size (default 100, max 500)
        - offset:  pagination offset within the filtered result set

    GET /transactions/{transaction_id}
        Returns a single transaction by id (404 if not found).

    GET /health
        Basic health check.

Run:
    uvicorn src.api.mock_transactions_api:app --reload --port 8000   (from the project root)

Then try:
    http://127.0.0.1:8000/docs                (interactive Swagger UI)
    http://127.0.0.1:8000/transactions
    http://127.0.0.1:8000/transactions?since=2025-06-01T00:00:00
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query

# Project layout: <root>/src/api/<this file>  ->  reads <root>/data/raw/transactions.json
# Override with the DE_DATA_DIR environment variable if your layout differs.
DATA_DIR = Path(os.environ.get("DE_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
DATA_PATH = DATA_DIR / "raw" / "transactions.json"

app = FastAPI(
    title="Mock Transactions API",
    description="Serves synthetic retail transactions for incremental extraction practice.",
    version="1.0.0",
)


def load_transactions() -> list[dict]:
    """
    Load transactions from disk on every request.

    Deliberately NOT cached in memory: reading fresh each time means you
    could, if you wanted, append new records to transactions.json while
    the server is running and see them show up on the next fetch -- a
    reasonable stand-in for "new data has landed."
    """
    if not DATA_PATH.exists():
        raise HTTPException(
            status_code=500,
            detail=f"{DATA_PATH.name} not found. Run generate_synthetic_transactions.py first.",
        )
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def parse_transaction_date(value: str) -> Optional[datetime]:
    """
    Parse the canonical transaction_date format. Returns None (instead of
    raising) for malformed values -- your synthetic dataset deliberately
    contains some, and a real API extracting from messy source data would
    face the same thing. Callers decide how to handle the None case.
    """
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/transactions")
def get_transactions(
    since: Optional[str] = Query(
        None,
        description=(
            "ISO datetime (e.g. 2025-06-01T00:00:00). "
            "Only return transactions after this timestamp."
        ),
    ),
    limit: int = Query(100, ge=1, le=500, description="Max records to return."),
    offset: int = Query(0, ge=0, description="Number of matching records to skip."),
):
    transactions = load_transactions()

    skipped_malformed = 0

    if since:
        try:
            since_dt = datetime.fromisoformat(since)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid 'since' value: {since!r}. "
                    "Expected ISO format, e.g. 2025-06-01T00:00:00."
                ),
            )

        filtered = []
        for t in transactions:
            parsed = parse_transaction_date(t["transaction_date"])
            if parsed is None:
                skipped_malformed += 1
                continue
            if parsed > since_dt:
                filtered.append(t)
        transactions = filtered

    # Keep results ordered so pagination/watermarking behaves predictably.
    # Malformed dates sort last (treated as "unknown" rather than crashing).
    transactions.sort(key=lambda t: parse_transaction_date(t["transaction_date"]) or datetime.max)

    total_matching = len(transactions)
    page = transactions[offset : offset + limit]

    return {
        "total_matching": total_matching,
        "returned": len(page),
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < total_matching else None,
        "skipped_malformed_dates": skipped_malformed,
        "transactions": page,
    }


@app.get("/transactions/{transaction_id}")
def get_transaction(transaction_id: str):
    transactions = load_transactions()
    for t in transactions:
        if t["transaction_id"] == transaction_id:
            return t
    raise HTTPException(status_code=404, detail=f"Transaction '{transaction_id}' not found.")
