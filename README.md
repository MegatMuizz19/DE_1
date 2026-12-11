# DE_1 — Retail Sales Data Engineering Platform

CSV/JSON -> Python -> mock API -> extraction -> PostgreSQL `raw` -> validation -> `quality` + `clean` (Phases 0-2).

```
mock API -> extractor -> data/extracted/*.csv -> load.py -> raw.transactions
                                                              |
              ref.products (load_reference.py) ---------> validate.py
                                                              |
                                          +-------------------+------------------+
                                          v                                      v
                                quality.quarantine                      clean.transactions
                           (bad rows + the rule they broke)      (typed, de-duplicated, fixed)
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
`Get-Content sql/004_clean_schema.sql | docker compose exec -T postgres psql -U de_user -d retail`
(PowerShell) or `python src/load.py --init-schema` for the raw schema.

## Data quality (Phase 2)

Raw data is never changed. `src/validate.py` checks every raw row against 10 rules and then:

- **Rejects** rows that break a rule: they are copied to `quality.quarantine` with the rule name and a reason.
  A row can break several rules and then appears once per rule.
- **Fixes** two problems instead of rejecting: category spelling/casing (`" ELECTRONICS "` -> `Electronics`) and
  duplicate `transaction_id`s (one copy is kept).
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
| `malformed_date` | `transaction_date` is not `YYYY-MM-DD HH:MM:SS` |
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
real data is never touched. One test generates 5,000 dirty rows and checks the validator against the
generator's answer key (`defect_report.json`).

## Layout

| Path | Purpose |
|---|---|
| `src/data_generation/` | Synthetic transactions + injected defects (`defect_report.json` = answer key) |
| `src/api/` | Mock FastAPI source system |
| `src/ingestion/` | API extractor (pagination, retries, watermark) |
| `src/load.py` | Idempotent loader into PostgreSQL `raw` |
| `src/load_reference.py` | Loads the valid-product list into `ref.products` |
| `src/validate.py` | Data quality rules, quarantine, and the clean table |
| `sql/` | DDL: `001` raw, `002` quality, `003` ref, `004` clean (run automatically on first container start) |
| `tests/` | Extractor, loader and validator tests |
| `Others/` | Early practice files, not part of the pipeline |