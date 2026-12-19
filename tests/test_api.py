"""Tests for the `since` filter in src/api/mock_transactions_api.py. No server needed."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "api"))
import mock_transactions_api as api  # noqa: E402


def row(txn_id: str, updated_at: str) -> dict:
    return {
        "transaction_id": txn_id,
        "transaction_date": "2025-01-01 10:00:00",  # old sale date for every row
        "updated_at": updated_at,
    }


def test_since_uses_updated_at_and_includes_the_boundary(monkeypatch):
    rows = [
        row("T1", "2025-05-31 23:59:59"),  # before the watermark
        row("T2", "2025-06-01 00:00:00"),  # exactly on it
        row("T3", "2025-06-02 09:00:00"),  # after it
    ]
    monkeypatch.setattr(api, "load_transactions", lambda: rows)

    result = api.get_transactions(since="2025-06-01T00:00:00", limit=100, offset=0)

    assert [t["transaction_id"] for t in result["transactions"]] == ["T2", "T3"]
