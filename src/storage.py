"""
Storage helper: the landing zone in S3 (or an S3-compatible stand-in)
=====================================================================

Small wrapper around boto3 so the rest of the pipeline never touches boto3 directly.
The extractor uploads batch files here; the loader lists and downloads them.

Design rules
  - Append-only: `upload_new_file` refuses to overwrite an existing object. A batch that
    was landed once is never changed.
  - Same code for local and real AWS: if S3_ENDPOINT_URL is set (e.g. http://localhost:9000)
    we talk to the local stand-in (RustFS); if it is empty we talk to real AWS S3.
  - Credentials come from environment variables / .env only, never from code.

Settings (environment variables or .env):
  S3_ENDPOINT_URL   e.g. http://localhost:9000  (leave empty for real AWS)
  S3_BUCKET         e.g. de1-landing
  S3_ACCESS_KEY     access key of the pipeline user
  S3_SECRET_KEY     secret key of the pipeline user
  S3_REGION         default us-east-1 (any value works for the local stand-in)

Smoke test (stand-in running, bucket and pipeline user created):

    python src/storage.py --check              # can we reach the bucket? list what is in it
    python src/storage.py --upload some.txt    # upload one file under test/ (never overwrites)
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

try:  # optional: read a local .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

logger = logging.getLogger("storage")

DEFAULT_REGION = "us-east-1"
# Folder (key prefix) inside the bucket where extracted batch files land.
LANDING_PREFIX = "raw/transactions/"


class ObjectAlreadyExistsError(Exception):
    """Raised when we try to upload to a key that is already in the bucket."""


class StorageError(Exception):
    """Raised for setup problems (missing settings, unreachable server, missing bucket)."""


def is_configured() -> bool:
    """True when an S3 bucket is set, i.e. the landing zone should be used."""
    return bool(os.environ.get("S3_BUCKET", "").strip())


def landing_key(file_name: str) -> str:
    """Bucket key for a batch file, e.g. raw/transactions/transactions_20261221_100000.csv"""
    return f"{LANDING_PREFIX}{file_name}"


def get_bucket() -> str:
    bucket = os.environ.get("S3_BUCKET", "").strip()
    if not bucket:
        raise StorageError("S3_BUCKET is not set (see .env.example).")
    return bucket


def get_client() -> BaseClient:
    """Build an S3 client from the environment. Fails early if keys are missing."""
    access_key = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("S3_SECRET_KEY", "").strip()
    if not access_key or not secret_key:
        raise StorageError("S3_ACCESS_KEY / S3_SECRET_KEY are not set (see .env.example).")
    endpoint = os.environ.get("S3_ENDPOINT_URL", "").strip() or None
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=os.environ.get("S3_REGION", "").strip() or DEFAULT_REGION,
        # Path-style (http://host/bucket/key) works with local servers that have no
        # bucket sub-domains. Small timeouts so a stopped server fails fast.
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 3},
        ),
    )


def check_bucket(client: BaseClient, bucket: str) -> None:
    """Raise StorageError with a plain message if the bucket cannot be used."""
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as e:
        code = str(e.response.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchBucket"):
            raise StorageError(f"Bucket '{bucket}' does not exist. Create it first.") from e
        if code in ("403", "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
            raise StorageError(
                f"Access to bucket '{bucket}' was refused ({code}). "
                "Check S3_ACCESS_KEY / S3_SECRET_KEY and the user's policy."
            ) from e
        raise StorageError(f"Could not use bucket '{bucket}': {code or e}") from e
    except BotoCoreError as e:
        raise StorageError(f"Could not reach the S3 server: {e}. Is it running?") from e


def object_exists(client: BaseClient, bucket: str, key: str) -> bool:
    try:
        client.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as e:
        if str(e.response.get("Error", {}).get("Code", "")) in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def upload_new_file(client: BaseClient, bucket: str, local_path: Path, key: str) -> None:
    """Upload local_path to bucket/key. Never overwrites: raises ObjectAlreadyExistsError."""
    local_path = Path(local_path)
    if not local_path.is_file():
        raise FileNotFoundError(f"File to upload not found: {local_path}")
    if object_exists(client, bucket, key):
        raise ObjectAlreadyExistsError(
            f"{bucket}/{key} already exists; landed files are never changed."
        )
    client.upload_file(str(local_path), bucket, key)
    logger.info("Uploaded %s -> s3://%s/%s", local_path.name, bucket, key)


def list_keys(client: BaseClient, bucket: str, prefix: str = "") -> list[str]:
    """All object keys under prefix, sorted (handles buckets with more than 1000 objects)."""
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        keys.extend(obj["Key"] for obj in page.get("Contents", []))
    return sorted(keys)


def download_file(client: BaseClient, bucket: str, key: str, local_path: Path) -> Path:
    """Download bucket/key to local_path (parent folders are created)."""
    local_path = Path(local_path)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    client.download_file(bucket, key, str(local_path))
    logger.info("Downloaded s3://%s/%s -> %s", bucket, key, local_path)
    return local_path


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check or test the S3 landing zone.")
    parser.add_argument("--check", action="store_true", help="test the connection, list objects")
    parser.add_argument("--upload", metavar="FILE", help="upload FILE under test/ (no overwrite)")
    args = parser.parse_args(argv)
    if not (args.check or args.upload):
        parser.print_help()
        return 0

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        client = get_client()
        bucket = get_bucket()
        check_bucket(client, bucket)
        logger.info("Bucket '%s' is reachable.", bucket)
        if args.upload:
            path = Path(args.upload)
            upload_new_file(client, bucket, path, f"test/{path.name}")
        if args.check or args.upload:
            keys = list_keys(client, bucket)
            logger.info("%d object(s) in the bucket", len(keys))
            for key in keys[:20]:
                logger.info("  %s", key)
    except (StorageError, ObjectAlreadyExistsError, FileNotFoundError) as e:
        logger.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
