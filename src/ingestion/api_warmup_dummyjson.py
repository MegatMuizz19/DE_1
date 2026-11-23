"""
API Extraction Warmup — dummyjson.com/products

Goal: get comfortable with the mechanics you'll need later for real ingestion:
  - making HTTP requests
  - handling pagination (page through all results, not just page 1)
  - handling errors (timeouts, bad status codes, malformed JSON)
  - basic retry logic

This is NOT the project pipeline — it's a deliberately small warmup script.
Run it directly: `python api_warmup_dummyjson.py`
"""

import csv
import json
import time

import requests

BASE_URL = "https://dummyjson.com/products"
PAGE_SIZE = 20  # dummyjson default page size
MAX_RETRIES = 3
TIMEOUT_SECONDS = 5
CSV_OUTPUT_PATH = "products_extracted.csv"
JSON_OUTPUT_PATH = "products_extracted.json"


def fetch_page(skip: int, limit: int = PAGE_SIZE) -> dict:
    """
    Fetch a single page of products, with basic retry + error handling.
    Raises the last exception if all retries fail.
    """
    params = {"skip": skip, "limit": limit}
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(BASE_URL, params=params, timeout=TIMEOUT_SECONDS)
            response.raise_for_status()  # raises for 4xx / 5xx status codes
            return response.json()

        except requests.exceptions.Timeout as e:
            last_error = e
            print(f"  [attempt {attempt}] timed out, retrying...")

        except requests.exceptions.HTTPError as e:
            # Don't retry client errors (4xx) — they won't fix themselves.
            status = e.response.status_code if e.response is not None else None
            if status is not None and 400 <= status < 500:
                print(f"  [attempt {attempt}] client error {status}, not retrying: {e}")
                raise
            last_error = e
            print(f"  [attempt {attempt}] server error, retrying...")

        except requests.exceptions.RequestException as e:
            # Covers connection errors, DNS failures, etc.
            last_error = e
            print(f"  [attempt {attempt}] request failed: {e}")

        except ValueError as e:
            # response.json() failed to parse — malformed JSON body
            last_error = e
            print(f"  [attempt {attempt}] could not parse JSON: {e}")

        time.sleep(1 * attempt)  # simple linear backoff

    raise RuntimeError(f"All {MAX_RETRIES} attempts failed for skip={skip}") from last_error


def fetch_all_products() -> list[dict]:
    """
    Page through the full product catalog and return a flat list of records.
    """
    all_products: list[dict] = []
    skip = 0

    while True:
        print(f"Fetching page at skip={skip} ...")
        data = fetch_page(skip=skip)

        products = data.get("products", [])
        total = data.get("total", 0)

        all_products.extend(products)

        skip += PAGE_SIZE
        if skip >= total:
            break

    return all_products


def save_to_json(products: list[dict], path: str = JSON_OUTPUT_PATH) -> None:
    """Save the raw extracted records as JSON, preserving nested structure."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(products, f, indent=2)
    print(f"Saved {len(products)} records to {path}")


def save_to_csv(products: list[dict], path: str = CSV_OUTPUT_PATH) -> None:
    """
    Save the extracted records as CSV.

    dummyjson products contain nested fields (e.g. 'dimensions', 'reviews',
    'meta') that don't fit naturally into flat CSV columns. Flatten the
    top-level scalar fields only, and json-encode anything nested so no
    data is silently dropped.
    """
    if not products:
        print("No products to save.")
        return

    # Collect the full set of top-level keys across all records, since not
    # every record is guaranteed to have identical fields.
    fieldnames = []
    for p in products:
        for key in p.keys():
            if key not in fieldnames:
                fieldnames.append(key)

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in products:
            row = {}
            for key in fieldnames:
                value = p.get(key)
                # Flatten nested dict/list fields into a JSON string so CSV
                # stays valid instead of throwing or silently truncating.
                if isinstance(value, (dict, list)):
                    row[key] = json.dumps(value)
                else:
                    row[key] = value
            writer.writerow(row)

    print(f"Saved {len(products)} records to {path}")


def main():
    products = fetch_all_products()
    print(f"\nFetched {len(products)} products total.\n")

    # Peek at a few fields to confirm the extraction actually worked
    for p in products[:5]:
        print(f"  id={p.get('id'):<4} title={p.get('title'):<30} price={p.get('price')}")

    print()
    save_to_json(products)
    save_to_csv(products)


if __name__ == "__main__":
    main()
