-- SettleSafe schema (PLAN §3.2). Idempotent: safe to run on every deploy.
-- Run as a superuser (the db-migrate Job). Tables are owned by settlesafe_owner;
-- application logins are members of settlesafe_rw (DML only, no DDL).

DO $$ BEGIN
  CREATE ROLE settlesafe_owner NOLOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
END $$;

DO $$ BEGIN
  CREATE ROLE settlesafe_rw NOLOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
END $$;

GRANT USAGE, CREATE ON SCHEMA public TO settlesafe_owner;
GRANT USAGE ON SCHEMA public TO settlesafe_rw;

SET ROLE settlesafe_owner;

CREATE TABLE IF NOT EXISTS merchants (
    merchant_id  TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    vpa          TEXT NOT NULL UNIQUE,
    bucket       SMALLINT NOT NULL CHECK (bucket BETWEEN 0 AND 9)
);

CREATE TABLE IF NOT EXISTS transactions (
    txn_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payer_vpa         TEXT NOT NULL,
    merchant_id       TEXT NOT NULL REFERENCES merchants (merchant_id),
    amount_paise      BIGINT NOT NULL CHECK (amount_paise > 0),
    status            TEXT NOT NULL CHECK (status IN ('SUCCESS', 'FAILED')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    settled_batch_id  TEXT NULL
);
CREATE INDEX IF NOT EXISTS transactions_unsettled_idx
    ON transactions (status, settled_batch_id, created_at);
CREATE INDEX IF NOT EXISTS transactions_batch_idx
    ON transactions (settled_batch_id);
CREATE INDEX IF NOT EXISTS transactions_created_idx
    ON transactions (created_at DESC);

CREATE TABLE IF NOT EXISTS settlement_batches (
    batch_id      TEXT PRIMARY KEY,
    track         TEXT NOT NULL CHECK (track IN ('stable', 'canary', 'manual')),
    buckets       INT[] NOT NULL,
    scope_start   TIMESTAMPTZ NOT NULL,
    scope_end     TIMESTAMPTZ NOT NULL,
    git_sha       TEXT NOT NULL,
    image_tag     TEXT NOT NULL,
    build_number  TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('running', 'finished', 'released', 'voided')),
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ NULL,
    result        JSONB NULL,
    recon_status  TEXT NULL CHECK (recon_status IN ('pass', 'fail'))
);
CREATE INDEX IF NOT EXISTS settlement_batches_started_idx
    ON settlement_batches (started_at DESC);

CREATE TABLE IF NOT EXISTS payouts (
    payout_id        BIGSERIAL PRIMARY KEY,
    batch_id         TEXT NOT NULL REFERENCES settlement_batches (batch_id),
    merchant_id      TEXT NOT NULL REFERENCES merchants (merchant_id),
    window_start     TIMESTAMPTZ NOT NULL,
    window_end       TIMESTAMPTZ NOT NULL,
    txn_count        INT NOT NULL CHECK (txn_count > 0),
    gross_paise      BIGINT NOT NULL CHECK (gross_paise >= 0),
    fee_paise        BIGINT NOT NULL CHECK (fee_paise >= 0),
    net_paise        BIGINT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('pending', 'released', 'voided')),
    idempotency_key  TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (window_end > window_start)
);
-- At most one live (non-voided) payout per (merchant, window). Voided payouts free the key.
CREATE UNIQUE INDEX IF NOT EXISTS payouts_idem_live
    ON payouts (idempotency_key) WHERE status <> 'voided';
CREATE INDEX IF NOT EXISTS payouts_batch_idx ON payouts (batch_id);
CREATE INDEX IF NOT EXISTS payouts_status_idx ON payouts (status);

CREATE TABLE IF NOT EXISTS shadow_payouts (
    run_id        TEXT NOT NULL,
    merchant_id   TEXT NOT NULL,
    window_start  TIMESTAMPTZ NOT NULL,
    window_end    TIMESTAMPTZ NOT NULL,
    txn_count     INT NOT NULL,
    gross         BIGINT NOT NULL,
    fee           BIGINT NOT NULL,
    net           BIGINT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, merchant_id, window_start)
);

CREATE TABLE IF NOT EXISTS recon_results (
    batch_id    TEXT PRIMARY KEY REFERENCES settlement_batches (batch_id),
    result      JSONB NOT NULL,
    passed      BOOLEAN NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gate_results (
    id            BIGSERIAL PRIMARY KEY,
    batch_id      TEXT NOT NULL,
    build_number  TEXT NOT NULL,
    git_sha       TEXT NOT NULL,
    checks        JSONB NOT NULL,
    verdict       TEXT NOT NULL CHECK (verdict IN ('pass', 'fail', 'needs_approval')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gate_results_created_idx ON gate_results (created_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO settlesafe_rw;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO settlesafe_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE settlesafe_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO settlesafe_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE settlesafe_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO settlesafe_rw;

RESET ROLE;
