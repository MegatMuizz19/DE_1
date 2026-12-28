# DE_1 — Retail Sales Data Engineering Platform

[![CI](https://github.com/MegatMuizz19/DE_1/actions/workflows/ci.yml/badge.svg)](https://github.com/MegatMuizz19/DE_1/actions/workflows/ci.yml)

CSV/JSON -> Python -> mock API -> incremental extraction -> PostgreSQL `raw` -> dbt: staging -> intermediate -> marts (Phases 0-6), run by Apache Airflow (Phase 7),
all started with Docker Compose (Phase 8), with an optional Metabase dashboard (Phase 10).
Extracted batches land in an S3 bucket (a local stand-in) before they are loaded.

```
mock API -> extractor -> S3 bucket (landing) ---> load.py -> raw.transactions
    ^                                              |  (same transaction)
    |  since = bookmark                            v
    +------------------------------------- raw.watermark
                                                   |
                                                   |
                         dbt: staging -> intermediate -> marts
              (ref.products, from load_reference.py, is the list of valid products)
```

## Business questions

**The data is synthetic.** I built the regional, category and seasonal patterns into the generator on
purpose, so these findings show the method (question, query, answer, action), not a real market.
The figures cover completed orders in 2025, on a fresh setup.

| Question | Answer | What I would do next |
|---|---|---|
| Which region drives sales? | Central brings in 33.8% and North 24.8%, together 58.6%. West is lowest at 10.4%. | Protect stock and service in Central and North. Find out why West is low before spending on it. |
| Which category drives sales? | Electronics earns the most (37.5% of sales). Clothing sells the most units (4,688, against 2,897 for Electronics). | Judge Electronics on revenue and Clothing on volume, and try bundles that add an Electronics item to a Clothing order. |
| When do we sell most? | November and December bring in 24.0% of the year's sales. December alone is 13.0%. | Plan stock and staff for the peak from September or October. |

![Metabase dashboard](docs/metabase_dashboard.png)

## Quick start

You need only Git and Docker Desktop (or Docker Engine with Compose).

```bash
git clone https://github.com/MegatMuizz19/DE_1.git
cd DE_1
docker compose up -d
```

The first run builds the image, generates the synthetic data and creates the storage bucket and
its limited user. It waits about a minute for the new storage keys to start working.

Then run the pipeline:

1. Show the Airflow password:
   `docker compose exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`
2. Open http://localhost:8080, log in as `admin`, switch on `de1_pipeline` and trigger it.
3. When all four tasks are green, check the result (4425 rows on a fresh setup):

```bash
docker compose exec postgres psql -U de_user -d retail -c "select count(*) from marts.fct_sales"
```

**Port already in use?** Copy `.env.example` to `.env` (`cp`, or `copy` on Windows), change
`POSTGRES_PORT`, `AIRFLOW_PORT` or another `*_PORT` value, and run `docker compose up -d` again.
If you change `S3_API_PORT`, change `S3_ENDPOINT_URL` to match.

| Command | Effect |
|---|---|
| `docker compose up -d` | Start; existing data is kept |
| `docker compose up -d --build` | Start after changing `airflow/Dockerfile` or library versions |
| `docker compose down` | Stop; data is kept |
| `docker compose down -v` | Stop and delete all databases and storage |

The default passwords in `docker-compose.yml` and `.env.example` are for this local setup only.

## Dashboard (Phase 10)

An optional [Metabase](https://www.metabase.com) dashboard shows completed sales from the marts.
The answers it gives are in
[Business questions](#business-questions).

Run the pipeline first (see [Quick start](#quick-start)), then:

```bash
docker compose --profile dashboard up -d      # add Metabase (it takes a few minutes the first time)
docker compose --profile dashboard down       # stop everything, keeping the data
```

Open http://localhost:3000, create a local admin account and add a PostgreSQL database: host
`postgres`, port `5432`, database `retail`, user `bi_reader`, password `bi_reader_local`
(or your `BI_PASSWORD`). That login can read the `marts` schema only.

The charts are saved in your own Metabase database, not in this repository, so a fresh clone
starts with an empty Metabase.

## Containerization (Phase 8)

One `docker-compose.yml` runs the whole local stack.

| Service | Job |
|---|---|
| `postgres` | The warehouse (and Airflow's own database) |
| `s3` | Local S3-compatible storage (RustFS), pinned to `1.1.0` |
| `api` | Mock transactions API, the source system |
| `airflow` | Runs the pipeline, including dbt |
| `setup` | Runs once: generates the data if there is none |
| `s3-setup` | Runs once: creates the bucket, policy and `pipeline` user if the keys do not work |
| `s3-init`, `airflow-db-init` | Run once: volume ownership, Airflow database |

Python library versions in the image are fixed by `airflow/constraints.txt`. To upgrade, edit the
pins, rebuild, test, and write the file again from `pip freeze`. The pins are for the image's
Python; an older Python on your computer may not be able to install them.

## Orchestration (Phase 7)

Apache Airflow 3.4.1 runs in Docker and starts the pipeline every day at 09:00 (Asia/Kuala_Lumpur):

```
extract -> load -> load_reference -> dbt_build
```

A task starts only when the one before it succeeds. A failed task is retried 3 times, 1 minute
apart, except `dbt_build`: a failed data test will not fix itself.

Start the stack and log in as in the [Quick start](#quick-start).
`de1_check` tests the connections to the API, storage and database.

- The mock API runs as the `api` service, so no separate `uvicorn` terminal is needed.
- Project libraries live in their own virtual environment inside the Airflow image.
- Airflow uses the limited `pipeline` storage key, not the admin login.
- This is a local learning setup (`standalone`), not a production deployment.

To see a retry, run `docker compose stop api`, trigger the pipeline, then `docker compose start api`
within about two minutes.

![extract waiting to retry](docs/airflow_retry.png)

## Cloud landing zone (Phase 4)

The extractor saves each batch in `data/extracted/`, then uploads the `.csv` and `.json` to
`raw/transactions/` in an S3 bucket. The loader reads new `.csv` files from that bucket.

The bucket is served by [RustFS](https://github.com/rustfs/rustfs), a local S3-compatible server
in Docker, so there is no AWS account and no cloud cost. The code uses `boto3`: for real AWS S3,
leave `S3_ENDPOINT_URL` empty and set a real region, bucket and keys. No code change is needed.

### Setup

`docker compose up` does this through the `s3-setup` service: it creates the bucket `de1-landing`,
the policy `de1-landing-rw` and the user `pipeline` with the keys in `S3_ACCESS_KEY` /
`S3_SECRET_KEY`. If those keys already work, it changes nothing. It uses the RustFS admin API;
on real AWS you would use IAM instead.

The console is at http://localhost:9001 (`S3_ADMIN_USER` / `S3_ADMIN_PASSWORD`). To check the
connection from your computer: `python src/storage.py --check`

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

## Running the scripts by hand

For development, you can run each step on your computer instead of in Airflow (Python 3.11+).

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                                 # Windows: copy .env.example .env
docker compose up -d                                 # sets up the data, bucket and databases
docker compose stop airflow api                      # you take over their jobs

uvicorn src.api.mock_transactions_api:app --port 8000             # leave running; use a 2nd terminal
python src/ingestion/extract_from_api.py --full                   # -> data/extracted/
python src/load.py                                                # -> Postgres raw.transactions
python src/load_reference.py                                      # -> ref.products (valid products)
dotenv run -- dbt build --project-dir dbt --profiles-dir dbt     # builds and tests the dbt models
```

Re-running any of these is safe: `load.py` skips files already in `raw.load_log`, and
`dbt build` rebuilds its views and tables each run.

If the database volume already existed before a file in `sql/` was added, apply that file manually, e.g.
`Get-Content sql/001_raw_schema.sql | docker compose exec -T postgres psql -U de_user -d retail`
(PowerShell) or `python src/load.py --init-schema` for the raw schema.

## Incremental loading (Phase 3)

After the first full load, each run pulls only rows that are new or changed.

- Every row has `updated_at`: when the source last changed it.
- The **watermark** (bookmark) is the newest `updated_at` loaded so far. It is stored in
  `raw.watermark`, and only `load.py` moves it, inside the same transaction that loads the rows.
  So the bookmark can never get ahead of the data, and a failed load loses nothing.
- The extractor reads the watermark and asks the API for rows with `updated_at >= watermark`.
  `>=` (not `>`) means rows sharing the boundary timestamp are never missed. The price is that
  a few rows are pulled again, which is harmless because dbt keeps one copy.
- The `int_sales_enriched` model keeps the **newest version** of each `transaction_id` (by `updated_at`). If the
  newest version breaks a rule it is quarantined and the transaction stays out of `clean`; an
  older good version never takes its place.

Try it with a simulated "new day" (30 new rows, 20 status changes, 1 corrupted update):

```bash
python src/data_generation/simulate_new_day.py --day 1   # use a higher --day each time
python src/ingestion/extract_from_api.py                 # no --full: log says INCREMENTAL since ...
python src/load.py
dotenv run -- dbt build --project-dir dbt --profiles-dir dbt
docker exec -it de1_postgres psql -U de_user -d retail -c "select * from raw.watermark"
```

The first incremental run needs at least one batch already loaded; with an empty
`raw.watermark` the extractor does a full pull.

## Data quality

Raw data is never changed. The dbt models check every raw row against 10 rules:

- **Rejected** rows appear in `intermediate.int_quarantine`, one row per broken rule, with the reason.
- **Fixed** instead of rejected: category spelling/casing, and repeated `transaction_id`s
  (only the newest version by `updated_at` is kept).
- **Counts** per rule are in `intermediate.int_quality_summary` (current state, no history).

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

```sql
select * from intermediate.int_quality_summary order by rows_failed desc;
select * from intermediate.int_quarantine where transaction_id = 'T000123';
```

## dbt models (Phases 5-6)

| Layer | Models | Job |
|---|---|---|
| `staging` | `stg_transactions`, `stg_products` | Real data types; no rows removed |
| `intermediate` | `int_quarantine`, `int_quality_summary`, `int_sales_enriched` | Rules, newest version, clean sales |
| `marts` | `fct_sales`, `dim_date`, `dim_customers`, `dim_products`, `dim_location` | Star schema for analysis |

### Star schema

| Table | One row per | `fct_sales` joins on |
|---|---|---|
| `fct_sales` | valid sale | |
| `dim_date` | calendar day | `date_day` |
| `dim_customers` | customer | `customer_id` |
| `dim_products` | product | `product_id` |
| `dim_location` | sales region | `region` |

`fct_sales` keeps every order status. For revenue, use completed orders only:

```sql
select region, count(*) as sales, round(sum(total_amount), 2) as revenue
from marts.fct_sales
where order_status = 'completed'
group by 1
order by 3 desc;
```

### Data tests

`dbt build` also checks the results: unique and filled keys, a `relationships` test for each of
the four dimensions, allowed values for order status, sales channel and payment method, and a rule
that only in-store sales have a `store_id`.

### Documentation site

Every table and column is described. To browse the descriptions and the lineage graph:

```bash
dotenv run -- dbt docs generate --project-dir dbt --profiles-dir dbt
dotenv run -- dbt docs serve --project-dir dbt --profiles-dir dbt --port 8082   # http://localhost:8082
```

![dbt lineage graph](docs/lineage_graph.png)

`dotenv run` loads `.env` first, because dbt does not read it itself. `dbt/profiles.yml` takes the
connection from those variables. This project uses dbt Core v1, because v2 did not yet support
Postgres when it was built (December 2026).

## Tests

```bash
pytest                                                          # Python code + dbt end to end
dotenv run -- dbt build --project-dir dbt --profiles-dir dbt   # models, data tests, unit tests
```

Database tests are skipped if Postgres is not running. `tests/test_dbt_pipeline.py` creates a
throwaway database (`retail_test`), loads 5,000 dirty rows, runs dbt and compares the result with
the generator's answer key (`defect_report.json`). S3 tests use `moto`, a fake S3.

### Continuous integration

`.github/workflows/ci.yml` runs on every push. On a fresh machine with its own PostgreSQL it runs
`ruff`, then `pytest` (a skipped test counts as a failure), then generates sample data, loads it
through the mock API and runs `dbt build`. The S3 upload is left out there; S3 code is tested with `moto`.

## Layout

| Path | Purpose |
|---|---|
| `src/data_generation/` | Synthetic transactions + injected defects (`defect_report.json` = answer key); `simulate_new_day.py` adds new and changed rows |
| `src/api/` | Mock FastAPI source system (`since` filters on `updated_at`) |
| `src/ingestion/` | API extractor (pagination, retries, reads the watermark from the database, uploads to S3) |
| `src/storage.py` | S3 helper (upload without overwrite, list, download) and connection check |
| `src/setup_data.py`, `src/setup_storage.py` | First-run setup used by Docker Compose |
| `src/load.py` | Idempotent loader into PostgreSQL `raw`; advances `raw.watermark` |
| `src/load_reference.py` | Loads the valid-product list into `ref.products` |
| `airflow/` | Airflow image (`Dockerfile`) and workflows (`dags/`) |
| `dbt/` | dbt project: models, data tests, unit tests and documentation |
| `.github/workflows/` | CI checks run on every push |
| `docs/` | Images used in this README |
| `metabase/` | Database and read-only login setup for the dashboard |
| `sql/` | DDL: `001` raw (+ watermark), `003` ref (run automatically on first container start) |
| `tests/` | API, extractor, loader, dbt pipeline, simulator and storage tests |
| `Others/` | Early practice files and the retired Python validator |