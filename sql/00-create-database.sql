-- For a standalone PostgreSQL installation, run against the postgres database.
SELECT 'CREATE DATABASE airport'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airport')\gexec
