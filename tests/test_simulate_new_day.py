"""Tests for src/data_generation/simulate_new_day.py. No services needed."""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "data_generation"))
import simulate_new_day as sim  # noqa: E402


def make_truth(n: int = 100) -> list[dict]:
    return [
        {
            "transaction_id": f"T{i:06d}",
            "transaction_date": "2025-03-01 10:00:00",
            "updated_at": "2025-03-01 10:00:00",
            "order_status": "pending",
            "quantity": 2,
        }
        for i in range(1, n + 1)
    ]


def test_new_day_adds_rows_and_stamps_updated_at():
    truth = make_truth()
    source = copy.deepcopy(truth)

    summary = sim.simulate_day(source, truth, day=1)

    assert len(source) == 100 + sim.NEW_ROWS
    assert summary["new"][0] == "T000101"  # ids continue after the highest existing one
    stamped = [r for r in source if r["updated_at"] == "2026-01-01 09:00:00"]
    assert len(stamped) == sim.NEW_ROWS + sim.STATUS_CHANGES + 1
    first = next(r for r in source if r["transaction_id"] == summary["changed"][0])
    assert first["order_status"] != "pending"


def test_corrupted_update_is_negative_and_the_same_day_cannot_run_twice():
    truth = make_truth()
    source = copy.deepcopy(truth)

    summary = sim.simulate_day(source, truth, day=1)

    bad = next(r for r in source if r["transaction_id"] == summary["corrupted"])
    assert bad["quantity"] < 0
    with pytest.raises(ValueError, match="already simulated"):
        sim.simulate_day(source, truth, day=1)
