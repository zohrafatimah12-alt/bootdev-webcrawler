-- BizLens AI schema, version 5 (review history, collection records, isolation
-- guards and indexes).
-- Older databases are upgraded by bizlens/db.py, which backs them up first.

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

CREATE TABLE IF NOT EXISTS analyses (
    id             INTEGER PRIMARY KEY,
    crawl_run_id   INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL CHECK (kind IN ('profile', 'swot', 'insights')),
    engine         TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('saved', 'no_accepted', 'failed')),
    prompt_version TEXT NOT NULL,
    based_on_id    INTEGER REFERENCES analyses(id),
    -- Exactly what was sent and received. The API key is never stored.
    request_system TEXT,
    request_prompt TEXT,
    request_schema TEXT,
    response_text  TEXT,
    usage          TEXT,
    error          TEXT
);

CREATE TABLE IF NOT EXISTS claims (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    analysis_id  INTEGER REFERENCES analyses(id) ON DELETE CASCADE,
    section      TEXT NOT NULL,
    statement    TEXT NOT NULL,
    label        TEXT NOT NULL CHECK (label IN (
        'company_stated', 'source_stated', 'independently_supported',
        'interpretation', 'hypothesis', 'needs_review', 'not_verified',
        'not_found')),
    review_note  TEXT NOT NULL DEFAULT '',
    human_review TEXT CHECK (human_review IN ('approved', 'rejected'))
);

CREATE TABLE IF NOT EXISTS claim_evidence (
    id        INTEGER PRIMARY KEY,
    claim_id  INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    excerpt   TEXT NOT NULL CHECK (length(trim(excerpt)) > 0)
);

-- SWOT items point at the claims they were reasoned from.
CREATE TABLE IF NOT EXISTS claim_basis (
    claim_id       INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    basis_claim_id INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    PRIMARY KEY (claim_id, basis_claim_id)
);

CREATE TABLE IF NOT EXISTS rejected_items (
    id          INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    section     TEXT NOT NULL,
    statement   TEXT NOT NULL,
    reason      TEXT NOT NULL,
    proposed    TEXT NOT NULL DEFAULT '[]'  -- the quotes or basis the model offered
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
    claim_id     INTEGER REFERENCES claims(id) ON DELETE SET NULL,
    analysis_id  INTEGER REFERENCES analyses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS competitors (
    id                    INTEGER PRIMARY KEY,
    company_id            INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    competitor_company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    name                  TEXT NOT NULL,
    status                TEXT NOT NULL CHECK (status IN ('hypothesis', 'user_confirmed', 'user_rejected')),
    url                   TEXT,
    origin                TEXT NOT NULL DEFAULT 'user' CHECK (origin IN ('user', 'source_lead')),
    excerpt               TEXT,
    source_id             INTEGER REFERENCES sources(id),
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

-- Written by Phase 3 only. Kept so original reports stay readable.
CREATE TABLE IF NOT EXISTS reports (
    id           INTEGER PRIMARY KEY,
    crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL,
    engine       TEXT NOT NULL,
    content      TEXT NOT NULL,           -- JSON
    analysis_id  INTEGER REFERENCES analyses(id)
);

CREATE INDEX IF NOT EXISTS idx_pages_run ON pages(crawl_run_id);
CREATE INDEX IF NOT EXISTS idx_claims_run ON claims(crawl_run_id);
CREATE INDEX IF NOT EXISTS idx_evidence_claim ON claim_evidence(claim_id);

-- Every decision the user makes about a claim, oldest first.
CREATE TABLE IF NOT EXISTS review_events (
    id         INTEGER PRIMARY KEY,
    claim_id   INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    decision   TEXT CHECK (decision IN ('approved', 'rejected')),  -- NULL = cleared
    previous   TEXT CHECK (previous IN ('approved', 'rejected')),
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_attempts (
    id            INTEGER PRIMARY KEY,
    requested_url TEXT NOT NULL,
    domain        TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN (
        'running', 'saved', 'failed', 'cancelled', 'interrupted')),
    message       TEXT NOT NULL DEFAULT '',
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    crawl_run_id  INTEGER REFERENCES crawl_runs(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_claims_analysis ON claims(analysis_id);
CREATE INDEX IF NOT EXISTS idx_runs_company ON crawl_runs(company_id);
CREATE INDEX IF NOT EXISTS idx_analyses_run ON analyses(crawl_run_id, kind, status);
CREATE INDEX IF NOT EXISTS idx_rejected_analysis ON rejected_items(analysis_id);
CREATE INDEX IF NOT EXISTS idx_review_claim ON review_events(claim_id);
CREATE UNIQUE INDEX IF NOT EXISTS unique_evidence
    ON claim_evidence(claim_id, source_id, excerpt);

-- One company's pages can never support another company's claim.
CREATE TRIGGER IF NOT EXISTS evidence_same_company
BEFORE INSERT ON claim_evidence
WHEN (SELECT company_id FROM sources WHERE id = NEW.source_id) IS NOT
     (SELECT r.company_id FROM claims c JOIN crawl_runs r ON r.id = c.crawl_run_id
      WHERE c.id = NEW.claim_id)
BEGIN
    SELECT RAISE(ABORT, 'evidence belongs to a different company');
END;

PRAGMA user_version = 5;
