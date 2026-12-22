# DE_1 — Retail Sales Data Engineering Platform

CSV/JSON -> Python -> mock API -> incremental extraction -> PostgreSQL `raw` -> validation -> `quality` + `clean` (Phases 0-4).
Extracted batches land in an S3 bucket (a local stand-in) before they are loaded.

```
mock API -> extractor -> S3 bucket (landing) ---> load.py -> raw.transactions
    ^                                              |  (same transaction)
    |  since = bookmark                            v
    +------------------------------------- raw.watermark
                                                   |
              ref.products (load_reference.py) --> validate.py
                                                   |
                                  +----------------+-----------------+
                                  v                                  v
                        quality.quarantine                  clean.transactions
                   (bad rows + the rule they broke)   (typed, newest version of each row)
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env            # Windows: copy .env.example .env
docker compose up -d            # Postgres 16; creates the schemas on first start

python src/data_generation/generate_synthetic_transactions.py     # -> data/raw/
uvicorn src.api.mock_transactions_api:app --port 8000             # leave running; use a 2nd terminal
python src/ingestion/extract_from_api.py --full                   # -> data/extracted/
python src/load.py                                                # -> Postgres raw.transactions
python src/load_reference.py                                      # -> ref.products (valid products)
python src/validate.py                                            # -> quality.quarantine + clean.transactions
```

Re-running any of these is safe: `load.py` skips files already in `raw.load_log`, and
`validate.py` never stores the same failure twice and rebuilds `clean.transactions` each run.

Check it worked:

```bash
docker exec -it de1_postgres psql -U de_user -d retail -c "select count(*) from clean.transactions"
```

If the database volume already existed before a file in `sql/` was added, apply that file manually, e.g.
`Get-Content sql/001_raw_schema.sql | docker compose exec -T postgres psql -U de_user -d retail`
(PowerShell) or `python src/load.py --init-schema` for the raw schema.

## Cloud landing zone (Phase 4)

The extractor saves each batch in `data/extracted/`, then uploads the `.csv` and `.json` to
`raw/transactions/` in an S3 bucket. The loader reads new `.csv` files from that bucket.

The bucket is served by [RustFS](https://github.com/rustfs/rustfs), a local S3-compatible server
in Docker, so there is no AWS account and no cloud cost. The code uses `boto3`: for real AWS S3,
leave `S3_ENDPOINT_URL` empty and set a real region, bucket and keys. No code change is needed.

### One-time setup

1. `docker compose up -d s3`, then open the console at http://localhost:9001 and log in with
   `S3_ADMIN_USER` / `S3_ADMIN_PASSWORD`.
2. Create the bucket `de1-landing`.
3. Create the policy `de1-landing-rw` (below), then a user `pipeline` with that policy.
4. Log in as `pipeline` and create an access key.
5. Put these in `.env` (never commit real keys):

```
S3_ENDPOINT_URL=http://localhost:9000
S3_BUCKET=de1-landing
S3_ACCESS_KEY=<pipeline access key>
S3_SECRET_KEY=<pipeline secret key>
S3_REGION=us-east-1
```

6. Check the connection: `python src/storage.py --check`

The policy lets the pipeline list, read and write this one bucket, and gives no delete permission:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
      "Resource": ["arn:aws:s3:::de1-landing"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject"],
      "Resource": ["arn:aws:s3:::de1-landing/*"]
    }
  ]
}
```

### How it behaves

- **Landed files are never overwritten.** The upload code refuses an existing name.
- **A failed upload exits with code 1.** The watermark does not move, so nothing is lost.
- **Files already in `raw.load_log` are skipped** without being downloaded.
- With `S3_BUCKET` empty, the pipeline uses local files only. `--local-only` (extractor) and
  `--source local` (loader) do the same for one run.

## Incremental loading (Phase 3)

After the first full load, each run pulls only rows that are new or changed.

- Every row has `updated_at`: when the source last changed it.
- The **watermark** (bookmark) is the newest `updated_at` loaded so far. It is stored in
  `raw.watermark`, and only `load.py` moves it, inside the same transaction that loads the rows.
  So the bookmark can never get ahead of the data, and a failed load loses nothing.
- The extractor reads the watermark and asks the API for rows with `updated_at >= watermark`.
  `>=` (not `>`) means rows sharing the boundary timestamp are never missed. The price is that
  a few rows are pulled again, which is harmless because the validator keeps one copy.
- `validate.py` keeps the **newest version** of each `transaction_id` (by `updated_at`). If the
  newest version breaks a rule it is quarantined and the transaction stays out of `clean`; an
  older good version never takes its place.

Try it with a simulated "new day" (30 new rows, 20 status changes, 1 corrupted update):

```bash
python src/data_generation/simulate_new_day.py --day 1   # use a higher --day each time
python src/ingestion/extract_from_api.py                 # no --full: log says INCREMENTAL since ...
python src/load.py
python src/validate.py
docker exec -it de1_postgres psql -U de_user -d retail -c "select * from raw.watermark"
```

The first incremental run needs at least one batch already loaded; with an empty
`raw.watermark` the extractor does a full pull.

## Data quality (Phase 2)

Raw data is never changed. `src/validate.py` checks every raw row against 10 rules and then:

- **Rejects** rows that break a rule: they are copied to `quality.quarantine` with the rule name and a reason.
  A row can break several rules and then appears once per rule.
- **Fixes** two problems instead of rejecting: category spelling/casing (`" ELECTRONICS "` -> `Electronics`) and
  repeated `transaction_id`s (only the newest version, by `updated_at`, is kept).
- **Builds** `clean.transactions`: typed columns, every row traceable to its raw row (`batch_id`, `source_row_number`).
- **Records** per-rule counts in `quality.check_results`.

| Rule | Rejects a row when... |
|---|---|
| `missing_customer_id` | `customer_id` is empty |
| `negative_quantity` | `quantity` is below 0 |
| `null_price` | `unit_price` is empty |
| `invalid_discount` | `discount_pct` is below 0 or above 100 |
| `unknown_region` | `region` is empty or not North/South/East/West/Central |
| `invalid_email` | `customer_email` is empty or not shaped like `a@b.c` |
| `total_amount_mismatch` | `total_amount` != price x quantity x (1 - discount) + shipping |
| `malformed_date` | `transaction_date` is not `YYYY-MM-DD HH:MM:SS` or is not a real date (e.g. `2025-02-30`) |
| `invalid_product_id` | `product_id` is not in `ref.products` |
| `unknown_category` | `category` is not a known category (ignoring spaces and casing) |

Look at the results:

```sql
select rule_name, count(*) from quality.quarantine group by 1 order by 2 desc;
select * from quality.quarantine where transaction_id = 'T000123';
select count(*) from clean.transactions;
```

## Tests

```bash
pytest          # loader and validator tests need Postgres running, otherwise they are skipped
```

The validator tests create a throwaway database (`retail_test`) and drop it afterwards, so your
real data is never touched. S3 tests use `moto`, a fake S3, so they need no server. One test generates 5,000 dirty rows and checks the validator against the
generator's answer key (`defect_report.json`).

## Layout

| Path | Purpose |
|---|---|
| `src/data_generation/` | Synthetic transactions + injected defects (`defect_report.json` = answer key); `simulate_new_day.py` adds new and changed rows |
| `src/api/` | Mock FastAPI source system (`since` filters on `updated_at`) |
| `src/ingestion/` | API extractor (pagination, retries, reads the watermark from the database, uploads to S3) |
| `src/storage.py` | S3 helper (upload without overwrite, list, download) and connection check |
| `src/load.py` | Idempotent loader into PostgreSQL `raw`; advances `raw.watermark` |
| `src/load_reference.py` | Loads the valid-product list into `ref.products` |
| `src/validate.py` | Data quality rules, quarantine, and the clean table |
| `sql/` | DDL: `001` raw (+ watermark), `002` quality, `003` ref, `004` clean (run automatically on first container start) |
| `tests/` | API, extractor, loader, validator, simulator and storage tests |
| `Others/` | Early practice files, not part of the pipeline |