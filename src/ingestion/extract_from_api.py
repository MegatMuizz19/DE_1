"""
Incremental API Extractor
==========================

Client for mock_transactions_api.py. Pulls transactions over HTTP using:

  - pagination        (limit/offset, follows `next_offset` until exhausted)
  - retries           (timeouts / 5xx / connection errors, with backoff;
                       4xx errors are NOT retried)
  - a watermark       (the newest transaction_date seen so far, persisted in
                       watermark.json, so the next run only asks for newer rows)

Each run writes its batch to extracted/transactions_<run_timestamp>.csv and .json.

Usage (start the mock API first: uvicorn src.api.mock_transactions_api:app --port 8000):

    python src/ingestion/extract_from_api.py              # incremental (uses watermark.json)
    python src/ingestion/extract_from_api.py --full       # ignore the watermark, pull everything
    python src/ingestion/extract_from_api.py --base-url http://127.0.0.1:8000 --page-size 100

Note on dirty data: rows whose transaction_date is malformed cannot be compared
to a watermark, so the API leaves them out of incremental pulls (it reports how
many in `skipped_malformed_dates`). They only appear in a --full run. That is a
real design decision for your validation phase: decide where those rows go.
"""

import argparse
import csv
import json
import logging
import os
import time
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

logger = logging.getLogger("extract")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.toml"


def load_config(path: Path = CONFIG_PATH) -> dict:
    """Read settings from config.toml and return them as a dictionary."""
    with open(path, "rb") as f:  # tomllib needs the file opened in binary mode ("rb")
        return tomllib.load(f)


CONFIG = load_config()

DEFAULT_BASE_URL = CONFIG["api"]["base_url"]
ENDPOINT = CONFIG["api"]["endpoint"]
PAGE_SIZE = CONFIG["api"]["page_size"]
TIMEOUT_SECONDS = CONFIG["api"]["timeout_seconds"]
MAX_RETRIES = CONFIG["retries"]["max_retries"]
# The DE_DATA_DIR environment variable still overrides the config if you set it.
_data_dir = os.environ.get("DE_DATA_DIR") or PROJECT_ROOT / CONFIG["paths"]["data_dir"]
DATA_DIR = Path(_data_dir)
OUTPUT_DIR = DATA_DIR / "extracted"
WATERMARK_PATH = OUTPUT_DIR / "watermark.json"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# ---------------------------------------------------------------------------
# HTTP layer: one page, with retries
# ---------------------------------------------------------------------------


def fetch_page(session: requests.Session, url: str, params: dict) -> dict:
    """Fetch one page. Retries transient failures; raises immediately on 4xx."""
    last_error: Optional[Exception] = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = session.get(url, params=params, timeout=TIMEOUT_SECONDS)
            response.raise_for_status()
            return response.json()

        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status is not None and 400 <= status < 500:
                # Client error: retrying the same bad request won't help.
                raise
            last_error = e
            logger.warning("Attempt %d/%d: server error %s", attempt, MAX_RETRIES, status)

        except requests.exceptions.Timeout as e:
            last_error = e
            logger.warning("Attempt %d/%d: timed out", attempt, MAX_RETRIES)

        except requests.exceptions.RequestException as e:
            last_error = e
            logger.warning(
                "Attempt %d/%d: request failed (%s)", attempt, MAX_RETRIES, e.__class__.__name__
            )

        except ValueError as e:  # response body was not valid JSON
            last_error = e
            logger.warning("Attempt %d/%d: invalid JSON in response", attempt, MAX_RETRIES)

        time.sleep(attempt)  # linear backoff: 1s, 2s, 3s

    raise RuntimeError(
        f"All {MAX_RETRIES} attempts failed for {url} params={params}"
    ) from last_error


# ---------------------------------------------------------------------------
# Extraction: walk every page
# ---------------------------------------------------------------------------


def extract_all(base_url: str, since: Optional[str], page_size: int) -> tuple[list[dict], int]:
    """
    Pull every page of /transactions (optionally filtered by `since`).
    Returns (records, skipped_malformed_dates_reported_by_api).
    """
    url = base_url.rstrip("/") + ENDPOINT
    records: list[dict] = []
    skipped_malformed = 0
    offset: Optional[int] = 0

    with requests.Session() as session:
        while offset is not None:
            params: dict = {"limit": page_size, "offset": offset}
            if since:
                params["since"] = since

            logger.info("Fetching offset=%s", offset)
            page = fetch_page(session, url, params)

            records.extend(page["transactions"])
            skipped_malformed = page.get("skipped_malformed_dates", 0)
            offset = page.get("next_offset")  # None when there are no more pages

    return records, skipped_malformed


# ---------------------------------------------------------------------------
# Watermark persistence
# ---------------------------------------------------------------------------


def parse_date(value) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value), DATE_FORMAT)
    except ValueError:
        return None


def load_watermark(path: Path = WATERMARK_PATH) -> Optional[str]:
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("last_watermark")


def save_watermark(value: str, path: Path = WATERMARK_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {"last_watermark": value, "updated_at": datetime.now().isoformat(timespec="seconds")},
            f,
            indent=2,
        )


def newest_valid_date(records: list[dict]) -> Optional[datetime]:
    """Newest transaction_date among rows whose date actually parses."""
    parsed = [d for d in (parse_date(r.get("transaction_date")) for r in records) if d is not None]
    return max(parsed) if parsed else None


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def save_batch(records: list[dict], run_ts: str) -> tuple[Path, Path]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT_DIR / f"transactions_{run_ts}.json"
    csv_path = OUTPUT_DIR / f"transactions_{run_ts}.csv"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)

    fieldnames: list[str] = []
    for r in records:
        for key in r:
            if key not in fieldnames:
                fieldnames.append(key)

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    return csv_path, json_path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(
        description="Incrementally extract transactions from the mock API."
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--page-size", type=int, default=PAGE_SIZE)
    parser.add_argument(
        "--full", action="store_true", help="Ignore the saved watermark and pull everything."
    )
    args = parser.parse_args()

    since = None if args.full else load_watermark()
    mode = "FULL load" if since is None else f"INCREMENTAL since {since}"
    logger.info("Mode: %s", mode)

    try:
        records, skipped_malformed = extract_all(args.base_url, since, args.page_size)
    except requests.exceptions.HTTPError as e:
        # 4xx raised straight from fetch_page (e.g. bad `since` value)
        logger.error("API rejected the request: %s", e)
        raise SystemExit(1)
    except RuntimeError as e:
        # fetch_page exhausted its retries; the original error is in __cause__
        logger.error("Extraction failed after %d attempts: %s", MAX_RETRIES, e.__cause__ or e)
        if isinstance(e.__cause__, requests.exceptions.ConnectionError):
            logger.error("Could not connect to %s. Is the mock API running?", args.base_url)
            logger.error("Start it with: uvicorn src.api.mock_transactions_api:app --port 8000")
        raise SystemExit(1)

    logger.info("Extracted %d records", len(records))
    if since and skipped_malformed:
        logger.warning(
            "API skipped %d rows with unparseable dates (they can only be pulled with --full)",
            skipped_malformed,
        )

    if not records:
        logger.info("Nothing new since the last watermark. Watermark unchanged.")
        return

    run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path, json_path = save_batch(records, run_ts)
    logger.info("Saved -> %s", csv_path)
    logger.info("Saved -> %s", json_path)

    newest = newest_valid_date(records)
    if newest is not None:
        save_watermark(newest.isoformat())
        logger.info("Watermark advanced to %s", newest.isoformat())
    else:
        logger.warning("No parseable dates in this batch; watermark unchanged.")


if __name__ == "__main__":
    main()
