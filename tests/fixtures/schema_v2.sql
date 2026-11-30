-- BizLens AI schema, version 2 (added the source_stated claim label).
-- Phase 2 fills companies, crawl_runs, pages, sources and fetch_failures.
-- The remaining tables are used from Phase 3 onwards.

CREATE TABLE IF NOT EXISTS companies (
    id          INTEGER PRIMARY KEY,
    domain      TEXT NOT NULL UNIQUE,
    name        TEXT,                    -- NULL until supported by evidence
    website_url TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_runs (
    id            INTEGER PRIMARY KEY,
    company_id    INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    requested_url TEXT NOT NULL,
    resolved_url  TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('completed', 'partial')),
    started_at    TEXT NOT NULL,
    finished_at   TEXT NOT NULL,
    warnings      TEXT NOT NULL DEFAULT '[]'   -- JSON array
);

CREATE TABLE IF NOT EXISTS sources (
    id          INTEGER PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    url         TEXT NOT NULL,
    name        TEXT NOT NULL,
    -- 'user_provided' pages are not assumed to be official.
    source_type TEXT NOT NULL CHECK (source_type IN (
        'company_website', 'user_provided', 'annual_report', 'filing',
        'competitor_website', 'government', 'research')),
    accessed_at TEXT NOT NULL,
    UNIQUE (company_id, url, accessed_at)
);

CREATE TABLE IF NOT EXISTS pages (
    id               INTEGER PRIMARY KEY,
    crawl_run_id     INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    source_id        INTEGER NOT NULL REFERENCES sources(id),
    url              TEXT NOT NULL,
    page_key         TEXT NOT NULL,
    page_type        TEXT NOT NULL,
    depth            INTEGER NOT NULL,
    title            TEXT NOT NULL,
    meta_description TEXT NOT NULL,
    heading          TEXT NOT NULL,
    first_paragraph  TEXT NOT NULL,
    text             TEXT NOT NULL,       -- evidence excerpts are checked against this
    text_truncated   INTEGER NOT NULL,
    content_hash     TEXT NOT NULL,
    json_ld          TEXT NOT NULL,       -- JSON array
    outgoing_links   TEXT NOT NULL,       -- JSON array
    image_urls       TEXT NOT NULL,       -- JSON array
    UNIQUE (crawl_run_id, page_key)
);

CREATE TABLE IF NOT EXISTS fetch_failures (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    url          TEXT NOT NULL,
    reason       TEXT NOT NULL,
    detail       TEXT NOT NULL,
    status       INTEGER
);

CREATE TABLE IF NOT EXISTS claims (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    section      TEXT NOT NULL,
    statement    TEXT NOT NULL,
    label        TEXT NOT NULL CHECK (label IN (
        'company_stated', 'source_stated', 'independently_supported',
        'interpretation', 'hypothesis', 'not_found'))
);

CREATE TABLE IF NOT EXISTS claim_evidence (
    id        INTEGER PRIMARY KEY,
    claim_id  INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    excerpt   TEXT NOT NULL CHECK (length(trim(excerpt)) > 0)
);

CREATE TABLE IF NOT EXISTS products (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    description  TEXT,
    users        TEXT,
    benefits     TEXT,
    price        TEXT,                    -- NULL means not found, never zero
    price_currency TEXT,
    price_unit   TEXT,
    role         TEXT,
    claim_id     INTEGER REFERENCES claims(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS competitors (
    id                    INTEGER PRIMARY KEY,
    company_id            INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    competitor_company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    name                  TEXT NOT NULL,
    status                TEXT NOT NULL CHECK (status IN ('hypothesis', 'user_confirmed')),
    UNIQUE (company_id, name)
);

CREATE TABLE IF NOT EXISTS comparison_metrics (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    metric       TEXT NOT NULL,
    value_text   TEXT,
    value_number REAL,
    unit         TEXT,
    claim_id     INTEGER REFERENCES claims(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL,
    engine       TEXT NOT NULL,
    content      TEXT NOT NULL            -- JSON
);

CREATE INDEX IF NOT EXISTS idx_pages_run ON pages(crawl_run_id);
CREATE INDEX IF NOT EXISTS idx_claims_run ON claims(crawl_run_id);
CREATE INDEX IF NOT EXISTS idx_evidence_claim ON claim_evidence(claim_id);

PRAGMA user_version = 2;
