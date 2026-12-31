-- Run once on the central PostgreSQL, connected to the target database as a superuser.
-- Creates one role and one schema. Nothing else in the database is changed.
-- Safe to run again.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hw_warehouse') THEN
        CREATE ROLE hw_warehouse LOGIN;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO hw_warehouse', current_database());
END $$;

CREATE SCHEMA IF NOT EXISTS hw_warehouse AUTHORIZATION hw_warehouse;

-- Then set the role's password. In psql this command does not leave it in the server log:
--   \password hw_warehouse
