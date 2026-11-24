# DE_1 — Retail Sales Data Engineering Platform

CSV/JSON -> Python -> mock API -> extraction -> PostgreSQL `raw` schema (Phase 0/1).

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env            # Windows: copy .env.example .env
docker compose up -d            # Postgres 16; creates the raw schema on first start

python src/data_generation/generate_synthetic_transactions.py     # -> data/raw/
uvicorn src.api.mock_transactions_api:app --port 8000             # leave running; use a 2nd terminal
python src/ingestion/extract_from_api.py --full                   # -> data/extracted/
python src/load.py                                                # -> Postgres raw.transactions
```

Re-running `python src/load.py` is safe: files already in `raw.load_log` are skipped.

Check it worked:

```bash
docker exec -it de1_postgres psql -U de_user -d retail -c "select count(*) from raw.transactions"
```

If the database volume already existed before `sql/` was added, apply the schema manually:
`python src/load.py --init-schema`.

## Tests

```bash
pytest          # loader tests need Postgres running, otherwise they are skipped
```

## Layout

| Path | Purpose |
|---|---|
| `src/data_generation/` | Synthetic transactions + injected defects (`defect_report.json` = answer key) |
| `src/api/` | Mock FastAPI source system |
| `src/ingestion/` | API extractor (pagination, retries, watermark) |
| `src/load.py` | Idempotent loader into PostgreSQL `raw` |
| `sql/` | DDL (runs automatically on first container start) |
