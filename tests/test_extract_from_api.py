"""Tests for src/ingestion/extract_from_api.py. No real API or database needed."""

import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "ingestion"))
import extract_from_api as extractor  # noqa: E402


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self.payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        return self.payload


class FakeSession:
    """Hands out prepared outcomes one at a time: exceptions are raised, responses returned."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(extractor.time, "sleep", lambda seconds: None)


def test_extract_all_follows_pages_until_done(monkeypatch):
    pages = {
        0: {"transactions": [{"id": 1}, {"id": 2}], "next_offset": 2},
        2: {"transactions": [{"id": 3}], "next_offset": None},
    }

    def fake_fetch_page(session, url, params):
        return pages[params["offset"]]

    monkeypatch.setattr(extractor, "fetch_page", fake_fetch_page)

    records, skipped = extractor.extract_all("http://fake", since=None, page_size=2)

    assert [r["id"] for r in records] == [1, 2, 3]
    assert skipped == 0


def test_extract_all_sends_since_to_the_api(monkeypatch):
    seen = []

    def fake_fetch_page(session, url, params):
        seen.append(params)
        return {"transactions": [], "next_offset": None}

    monkeypatch.setattr(extractor, "fetch_page", fake_fetch_page)

    extractor.extract_all("http://fake", since="2025-01-01T00:00:00", page_size=2)

    assert seen[0]["since"] == "2025-01-01T00:00:00"


def test_fetch_page_recovers_after_a_timeout():
    session = FakeSession([requests.exceptions.Timeout(), FakeResponse(200, {"ok": True})])

    result = extractor.fetch_page(session, "http://fake", {})

    assert result == {"ok": True}
    assert session.calls == 2


def test_fetch_page_gives_up_after_max_retries():
    failures = [requests.exceptions.Timeout() for _ in range(extractor.MAX_RETRIES)]
    session = FakeSession(failures)

    with pytest.raises(RuntimeError):
        extractor.fetch_page(session, "http://fake", {})

    assert session.calls == extractor.MAX_RETRIES


def test_fetch_page_does_not_retry_client_errors():
    session = FakeSession([FakeResponse(400)])

    with pytest.raises(requests.exceptions.HTTPError):
        extractor.fetch_page(session, "http://fake", {})

    assert session.calls == 1


def test_upload_batch_puts_files_in_the_landing_folder(tmp_path, monkeypatch):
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
    csv_path = tmp_path / "transactions_20260101_000000.csv"
    json_path = tmp_path / "transactions_20260101_000000.json"
    csv_path.write_text("a\n1\n")
    json_path.write_text("[]")

    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-landing")
        extractor.upload_batch([csv_path, json_path])
        keys = storage.list_keys(storage.get_client(), "test-landing")
        assert keys == [
            "raw/transactions/transactions_20260101_000000.csv",
            "raw/transactions/transactions_20260101_000000.json",
        ]
        # landing the same batch again is refused: batches are append-only
        with pytest.raises(storage.ObjectAlreadyExistsError):
            extractor.upload_batch([csv_path])
