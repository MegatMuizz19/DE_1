"""
First-run setup: create the bucket and the limited `pipeline` user
=================================================================

docker compose runs this once after the S3 server starts, so nobody has to click through
the web console. If the pipeline's keys already work, it changes nothing.

It logs in as the S3 admin (S3_ADMIN_USER / S3_ADMIN_PASSWORD) and, for the keys in
S3_ACCESS_KEY / S3_SECRET_KEY, creates:
  1. the bucket S3_BUCKET
  2. a policy that can list, read and write that bucket only (no delete)
  3. a user with that policy

Buckets are standard S3 (boto3). Users and policies use the RustFS admin API, so this
script is for the local stand-in only; on real AWS you would use IAM.
"""

import json
import logging
import os
import sys
import time

import boto3
import requests
from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.client import BaseClient
from botocore.config import Config
from botocore.credentials import Credentials
from botocore.exceptions import BotoCoreError, ClientError

import storage

logger = logging.getLogger("setup_storage")

ADMIN_PATH = "/rustfs/admin/v3"


def policy_document(bucket: str) -> dict:
    """What the pipeline may do: list, read and write one bucket. No delete."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
                "Resource": [f"arn:aws:s3:::{bucket}"],
            },
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:PutObject"],
                "Resource": [f"arn:aws:s3:::{bucket}/*"],
            },
        ],
    }


def pipeline_can_use(bucket: str) -> bool:
    try:
        storage.check_bucket(storage.get_client(), bucket)
        return True
    except storage.StorageError:
        return False


def admin_client() -> BaseClient:
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
        aws_access_key_id=os.environ["S3_ADMIN_USER"],
        aws_secret_access_key=os.environ["S3_ADMIN_PASSWORD"],
        region_name=os.environ.get("S3_REGION") or storage.DEFAULT_REGION,
        config=Config(s3={"addressing_style": "path"}, connect_timeout=5),
    )


def wait_for_server(client: BaseClient, attempts: int = 30, delay: float = 2) -> None:
    """The server needs a few seconds after its container starts."""
    for attempt in range(1, attempts + 1):
        try:
            client.list_buckets()
            return
        except (BotoCoreError, ClientError) as e:
            if attempt == attempts:
                raise storage.StorageError(f"S3 server not ready or admin login wrong: {e}") from e
            time.sleep(delay)


def admin_call(method: str, path: str, params: dict, body: dict | None = None) -> str:
    """One signed call to the RustFS admin API. Returns the response text."""
    url = f"{os.environ['S3_ENDPOINT_URL']}{ADMIN_PATH}/{path}"
    url = requests.Request(method, url, params=params).prepare().url
    data = json.dumps(body).encode() if body is not None else b""
    request = AWSRequest(method=method, url=url, data=data)
    credentials = Credentials(os.environ["S3_ADMIN_USER"], os.environ["S3_ADMIN_PASSWORD"])
    region = os.environ.get("S3_REGION") or storage.DEFAULT_REGION
    S3SigV4Auth(credentials, "s3", region).add_auth(request)
    response = requests.request(method, url, data=data, headers=dict(request.headers), timeout=15)
    if not response.ok:
        raise storage.StorageError(
            f"Admin call {path} failed: HTTP {response.status_code} {response.text[:300]}"
        )
    return response.text


def why_refused(bucket: str) -> str:
    """Collect what the server says, for the error message. Contains no secrets."""
    try:
        storage.get_client().list_objects_v2(Bucket=bucket, MaxKeys=1)
        listing = "listing works"
    except (BotoCoreError, ClientError) as e:
        listing = f"listing fails: {e}"
    try:
        user = admin_call("GET", "user-info", {"accessKey": os.environ["S3_ACCESS_KEY"]})
    except (storage.StorageError, requests.RequestException) as e:
        user = str(e)
    return f"{listing} | the server's record of the user: {user[:300]}"


def wait_for_access(bucket: str, attempts: int = 60, delay: float = 3) -> bool:
    """A new user's permissions can take a while to apply, so keep trying (about 3 minutes)."""
    started = time.monotonic()
    for attempt in range(1, attempts + 1):
        if pipeline_can_use(bucket):
            logger.info("The new keys work after %.0f seconds", time.monotonic() - started)
            return True
        if attempt < attempts:
            time.sleep(delay)
    return False


def set_up() -> bool:
    """Create what is missing. Returns False if everything already worked."""
    bucket = storage.get_bucket()
    admin = admin_client()
    wait_for_server(admin)
    if pipeline_can_use(bucket):
        logger.info("Bucket '%s' and the pipeline keys already work, nothing to do", bucket)
        return False

    if bucket not in [b["Name"] for b in admin.list_buckets()["Buckets"]]:
        admin.create_bucket(Bucket=bucket)
        logger.info("Created bucket '%s'", bucket)

    user = os.environ["S3_ACCESS_KEY"]
    policy = f"{bucket}-rw"
    admin_call("PUT", "add-canned-policy", {"name": policy}, policy_document(bucket))
    admin_call(
        "PUT",
        "add-user",
        {"accessKey": user},
        {"secretKey": os.environ["S3_SECRET_KEY"], "status": "enabled"},
    )
    admin_call(
        "PUT",
        "set-user-or-group-policy",
        {"policyName": policy, "userOrGroup": user, "isGroup": "false"},
    )
    if not wait_for_access(bucket):
        raise storage.StorageError(
            f"Setup ran, but the pipeline keys still cannot use the bucket: {why_refused(bucket)}"
        )
    logger.info("Created user '%s' with policy '%s'", user, policy)
    return True


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        set_up()
    except (storage.StorageError, BotoCoreError, ClientError, requests.RequestException) as e:
        logger.error("%s", e)
        return 1
    except KeyError as e:
        logger.error("Missing setting %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
