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


def test_watermark_round_trip(tmp_path):
    path = tmp_path / "watermark.json"
    extractor.save_watermark("2025-12-30T19:32:59", path)
    assert extractor.load_watermark(path) == "2025-12-30T19:32:59"


def test_load_watermark_returns_none_when_file_missing(tmp_path):
    assert extractor.load_watermark(tmp_path / "nope.json") is None


def test_parse_date_returns_none_for_malformed_date():
    assert extractor.parse_date("not-a-date") is None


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
