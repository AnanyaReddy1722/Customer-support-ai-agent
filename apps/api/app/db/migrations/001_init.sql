-- 001: extensions, knowledge base, mock customer domain.

CREATE EXTENSION IF NOT EXISTS vector;

-- ───────────────────────── Knowledge base ─────────────────────────
CREATE TABLE IF NOT EXISTS kb_chunks (
    id              TEXT PRIMARY KEY,               -- "<doc_id>::<ordinal>"
    doc_id          TEXT        NOT NULL,
    doc_title       TEXT        NOT NULL,
    doc_type        TEXT        NOT NULL CHECK (doc_type IN ('policy', 'troubleshooting')),
    section_path    TEXT        NOT NULL,           -- "Refund Policy > Pro > Annual plans"
    tiers           TEXT[]      NOT NULL,           -- {'pro'} / {'free','pro'} / {'all'}
    effective_date  DATE        NOT NULL,
    version         TEXT        NOT NULL,
    ordinal         INT         NOT NULL,
    content         TEXT        NOT NULL,           -- raw section text shown as a citation
    embed_text      TEXT        NOT NULL,           -- breadcrumb + content (what is embedded)
    token_count     INT         NOT NULL,
    content_hash    TEXT        NOT NULL,           -- lets re-ingest skip unchanged chunks
    embedding       vector(1536) NOT NULL,
    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('english', embed_text)) STORED,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS kb_chunks_embedding_hnsw
    ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS kb_chunks_tsv_gin   ON kb_chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS kb_chunks_tiers_gin ON kb_chunks USING gin (tiers);
CREATE INDEX IF NOT EXISTS kb_chunks_doc_id    ON kb_chunks (doc_id);

-- ───────────────────────── Mock customer domain ─────────────────────────
CREATE TABLE IF NOT EXISTS customers (
    id               TEXT PRIMARY KEY,
    email            TEXT UNIQUE NOT NULL,
    full_name        TEXT NOT NULL,
    company          TEXT,
    tier             TEXT NOT NULL CHECK (tier IN ('free', 'pro', 'enterprise')),
    contract_status  TEXT NOT NULL CHECK (contract_status IN ('active', 'past_due', 'cancelled')),
    contract_start   DATE NOT NULL,
    contract_end     DATE,
    billing_cycle    TEXT NOT NULL CHECK (billing_cycle IN ('monthly', 'annual', 'none')),
    verification_pin TEXT NOT NULL,                -- mock 4-digit PIN the user must state
    region           TEXT NOT NULL,
    seats            INT  NOT NULL DEFAULT 1,
    notification_preference TEXT NOT NULL DEFAULT 'email',
    account_manager  TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS invoices (
    id           TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(id),
    amount_usd   NUMERIC(10, 2) NOT NULL,
    description  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('paid', 'open', 'refunded', 'partially_refunded')),
    issued_on    DATE NOT NULL,
    refunded_usd NUMERIC(10, 2) NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS invoices_customer ON invoices (customer_id);

CREATE TABLE IF NOT EXISTS refunds (
    id               TEXT PRIMARY KEY,
    idempotency_key  TEXT UNIQUE NOT NULL,
    customer_id      TEXT NOT NULL REFERENCES customers(id),
    invoice_id       TEXT NOT NULL REFERENCES invoices(id),
    amount_usd       NUMERIC(10, 2) NOT NULL,
    reason           TEXT NOT NULL,
    session_id       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tickets (
    id            TEXT PRIMARY KEY,
    customer_id   TEXT REFERENCES customers(id),
    session_id    TEXT,
    category      TEXT NOT NULL,
    priority      TEXT NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    summary       TEXT NOT NULL,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,   -- confidence report, transcript ref, etc.
    status        TEXT NOT NULL DEFAULT 'open',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS account_audit_log (
    id           BIGSERIAL PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(id),
    field        TEXT NOT NULL,
    old_value    TEXT,
    new_value    TEXT,
    session_id   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
