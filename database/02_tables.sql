-- Optional: the application creates and updates its tables itself every time it starts.
-- Use this file only to create them by hand. Run it with psql, after 01_setup.sql:
--   psql -h HOST -U hw_warehouse -d DATABASE -f database/02_tables.sql
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE hw_warehouse;
SET LOCAL search_path TO hw_warehouse;
\ir ../backend/app/schema.sql
COMMIT;
