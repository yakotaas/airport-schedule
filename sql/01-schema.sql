CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS airport;
SET search_path = airport, public;

CREATE TABLE IF NOT EXISTS accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    login varchar(32) UNIQUE NOT NULL,
    email varchar(254) UNIQUE,
    password_hash text NOT NULL,
    full_name varchar(120) NOT NULL,
    role text NOT NULL CHECK (role IN ('USER', 'OPERATOR', 'ADMIN')),
    email_confirmed boolean NOT NULL DEFAULT false,
    is_blocked boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS airports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name varchar(120) NOT NULL,
    city varchar(120) NOT NULL,
    country varchar(120) NOT NULL
);

CREATE TABLE IF NOT EXISTS flights (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    flight_number varchar(20) NOT NULL,
    departure_airport_id uuid NOT NULL REFERENCES airports(id),
    arrival_airport_id uuid NOT NULL REFERENCES airports(id),
    departure_at timestamptz NOT NULL,
    arrival_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN
        ('SCHEDULED', 'DELAYED', 'CANCELLED', 'DEPARTED', 'ARRIVED')),
    CHECK (departure_airport_id <> arrival_airport_id),
    CHECK (arrival_at > departure_at),
    UNIQUE (flight_number, departure_at)
);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash bytea PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    purpose text NOT NULL CHECK (purpose IN ('confirm', 'reset', 'session')),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS tokens_account_idx ON tokens(account_id);
CREATE INDEX IF NOT EXISTS flights_departure_idx ON flights(departure_at);

