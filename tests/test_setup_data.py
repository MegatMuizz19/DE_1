import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import setup_data  # noqa: E402


def test_generates_once_then_leaves_data_alone(tmp_path):
    assert setup_data.ensure_data(tmp_path) is True
    served = tmp_path / "raw" / "transactions.json"
    served.write_text("changed by a simulated day", encoding="utf-8")

    assert setup_data.ensure_data(tmp_path) is False
    assert served.read_text(encoding="utf-8") == "changed by a simulated day"


def test_refuses_to_overwrite_half_a_dataset(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "transactions.json").write_text("[]", encoding="utf-8")

    with pytest.raises(RuntimeError, match="incomplete"):
        setup_data.ensure_data(tmp_path)
