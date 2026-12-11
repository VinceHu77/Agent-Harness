-- Order, customer and ticket tables from feature/customer-service at 83ff197.
CREATE TABLE IF NOT EXISTS customers (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    tier       TEXT NOT NULL,          -- basic / silver / gold
    points     INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL,          -- active / closed
    tenant_id  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id             TEXT PRIMARY KEY,
    customer_id    TEXT NOT NULL,
    status         TEXT NOT NULL,      -- paid / shipped / delivered / closed
    paid_cents     INTEGER NOT NULL,
    refunded_cents INTEGER NOT NULL DEFAULT 0,
    items_json     TEXT NOT NULL DEFAULT '[]',
    tenant_id      TEXT NOT NULL,
    carrier        TEXT NOT NULL DEFAULT '',
    tracking       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL,
    subject     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    tags        TEXT NOT NULL DEFAULT '',
    escalated_to TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
