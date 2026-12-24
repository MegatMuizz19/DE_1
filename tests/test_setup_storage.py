import sys
from pathlib import Path

import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import setup_storage  # noqa: E402

SETTINGS = {
    "S3_ENDPOINT_URL": "",  # empty = AWS addresses, which moto fakes
    "S3_BUCKET": "test-bucket",
    "S3_ACCESS_KEY": "pipeline",
    "S3_SECRET_KEY": "pipeline-secret",
    "S3_ADMIN_USER": "admin",
    "S3_ADMIN_PASSWORD": "admin-secret",
    "S3_REGION": "us-east-1",
}


@pytest.fixture
def fake_s3(monkeypatch):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        yield


def test_policy_has_no_delete():
    actions = [a for s in setup_storage.policy_document("b")["Statement"] for a in s["Action"]]
    assert not any("Delete" in a or "*" in a for a in actions)


def test_does_nothing_when_keys_already_work(fake_s3, monkeypatch):
    setup_storage.admin_client().create_bucket(Bucket="test-bucket")
    monkeypatch.setattr(setup_storage, "admin_call", lambda *a: pytest.fail("changed users"))

    assert setup_storage.set_up() is False


def test_creates_bucket_policy_and_user(fake_s3, monkeypatch):
    calls = []
    answers = iter([False, True])  # keys fail before setup, work after
    monkeypatch.setattr(setup_storage, "pipeline_can_use", lambda bucket: next(answers))
    monkeypatch.setattr(setup_storage, "admin_call", lambda method, path, *a: calls.append(path))

    assert setup_storage.set_up() is True
    buckets = setup_storage.admin_client().list_buckets()["Buckets"]
    assert [b["Name"] for b in buckets] == ["test-bucket"]
    assert calls == ["add-canned-policy", "add-user", "set-user-or-group-policy"]


def test_admin_call_is_signed_and_reports_errors(fake_s3, monkeypatch):
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://s3:9000")
    sent = {}

    class Refused:
        ok = False
        status_code = 403
        text = "AccessDenied"

    def fake_request(method, url, data, headers, timeout):
        sent.update(url=url, headers=headers)
        return Refused()

    monkeypatch.setattr(setup_storage.requests, "request", fake_request)

    with pytest.raises(setup_storage.storage.StorageError, match="403"):
        setup_storage.admin_call("PUT", "add-user", {"accessKey": "pipeline"}, {"secretKey": "x"})
    assert sent["url"] == "http://s3:9000/rustfs/admin/v3/add-user?accessKey=pipeline"
    assert sent["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert "X-Amz-Content-SHA256" in sent["headers"]


def test_waits_until_new_keys_work(monkeypatch):
    answers = iter([False, False, True])
    waits = []
    monkeypatch.setattr(setup_storage, "pipeline_can_use", lambda bucket: next(answers))
    monkeypatch.setattr(setup_storage.time, "sleep", waits.append)

    assert setup_storage.wait_for_access("test-bucket") is True
    assert len(waits) == 2
