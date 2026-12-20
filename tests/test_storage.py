"""Tests for src/storage.py. They use a fake S3 (moto) in memory: no Docker, no network."""

import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import storage  # noqa: E402

BUCKET = "test-landing"


@pytest.fixture(autouse=True)
def s3_env(monkeypatch):
    monkeypatch.setenv("S3_ENDPOINT_URL", "")  # moto fakes real AWS, so no custom endpoint
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_ACCESS_KEY", "testing")
    monkeypatch.setenv("S3_SECRET_KEY", "testing")
    monkeypatch.setenv("S3_REGION", "us-east-1")


@pytest.fixture()
def client():
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield storage.get_client()


def test_upload_list_download_roundtrip(client, tmp_path):
    src = tmp_path / "a.csv"
    src.write_text("x,y\n1,2\n")
    storage.upload_new_file(client, BUCKET, src, "raw/a.csv")
    assert storage.list_keys(client, BUCKET, "raw/") == ["raw/a.csv"]
    out = storage.download_file(client, BUCKET, "raw/a.csv", tmp_path / "dl" / "a.csv")
    assert out.read_text() == "x,y\n1,2\n"


def test_upload_never_overwrites(client, tmp_path):
    src = tmp_path / "a.csv"
    src.write_text("first")
    storage.upload_new_file(client, BUCKET, src, "raw/a.csv")
    src.write_text("second")
    with pytest.raises(storage.ObjectAlreadyExistsError):
        storage.upload_new_file(client, BUCKET, src, "raw/a.csv")
    out = storage.download_file(client, BUCKET, "raw/a.csv", tmp_path / "back.csv")
    assert out.read_text() == "first"


def test_upload_missing_local_file(client, tmp_path):
    with pytest.raises(FileNotFoundError):
        storage.upload_new_file(client, BUCKET, tmp_path / "nope.csv", "raw/nope.csv")


def test_list_keys_filters_by_prefix_and_sorts(client, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("hi")
    for key in ["raw/b.csv", "raw/a.csv", "other/c.csv"]:
        storage.upload_new_file(client, BUCKET, f, key)
    assert storage.list_keys(client, BUCKET, "raw/") == ["raw/a.csv", "raw/b.csv"]
    assert len(storage.list_keys(client, BUCKET)) == 3


def test_check_bucket_missing_gives_clear_error(client):
    with pytest.raises(storage.StorageError, match="does not exist"):
        storage.check_bucket(client, "no-such-bucket")


def test_missing_settings_fail_loudly(monkeypatch):
    monkeypatch.delenv("S3_ACCESS_KEY")
    with pytest.raises(storage.StorageError, match="S3_ACCESS_KEY"):
        storage.get_client()
    monkeypatch.setenv("S3_BUCKET", "")
    with pytest.raises(storage.StorageError, match="S3_BUCKET"):
        storage.get_bucket()
