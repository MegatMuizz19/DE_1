-- Prepares Postgres for Metabase. Safe to run again and again.

-- 1. A database where Metabase keeps its own records (accounts, charts, dashboards).
SELECT 'CREATE DATABASE metabase'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'metabase') \gexec

-- 2. A read-only login that Metabase uses to look at our data.
SELECT 'CREATE ROLE bi_reader'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') \gexec

ALTER ROLE bi_reader WITH LOGIN PASSWORD :'bi_password';

-- 3. It may read the marts schema and nothing else.
CREATE SCHEMA IF NOT EXISTS marts;
GRANT USAGE ON SCHEMA marts TO bi_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA marts TO bi_reader;
-- dbt replaces the mart tables on every run; this gives the new ones the same permission.
ALTER DEFAULT PRIVILEGES IN SCHEMA marts GRANT SELECT ON TABLES TO bi_reader;
