CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE companies (
    nse_symbol VARCHAR(25) PRIMARY KEY,
    bse_code VARCHAR(10) UNIQUE,
    isin VARCHAR(12) UNIQUE,
    company_name TEXT NOT NULL,
    sector TEXT,
    is_financial_sector BOOLEAN DEFAULT FALSE,
    cap_tier VARCHAR(15) CHECK (cap_tier IN ('LARGE_CAP', 'MID_CAP', 'SMALL_CAP')),
    mcap_rank INTEGER,
    market_cap_cr NUMERIC(15,2),
    aliases TEXT[],
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE daily_prices (
    trade_date DATE NOT NULL,
    nse_symbol VARCHAR(25) REFERENCES companies(nse_symbol) ON DELETE CASCADE,
    open_price NUMERIC(12,2),
    high_price NUMERIC(12,2),
    low_price NUMERIC(12,2),
    close_price NUMERIC(12,2),
    volume BIGINT,
    delivery_qty BIGINT,
    delivery_pct NUMERIC(5,2),
    PRIMARY KEY (trade_date, nse_symbol)
);
SELECT create_hypertable('daily_prices', 'trade_date', if_not_exists => TRUE);

CREATE TABLE annual_financials (
    nse_symbol VARCHAR(25) REFERENCES companies(nse_symbol) ON DELETE CASCADE,
    fiscal_year INTEGER NOT NULL,
    revenue NUMERIC(15,2),
    gross_profit NUMERIC(15,2),
    ebitda NUMERIC(15,2),
    pat NUMERIC(15,2),
    cfo NUMERIC(15,2) NOT NULL,
    capex NUMERIC(15,2) DEFAULT 0,
    fcf NUMERIC(15,2) GENERATED ALWAYS AS (cfo - capex) STORED,
    total_debt NUMERIC(15,2) DEFAULT 0,
    shareholder_equity NUMERIC(15,2),
    interest_paid NUMERIC(15,2) DEFAULT 0,
    promoter_holding_pct NUMERIC(5,2),
    promoter_pledge_pct NUMERIC(5,2) DEFAULT 0,
    fii_holding_pct NUMERIC(5,2),
    dii_holding_pct NUMERIC(5,2),
    auditor_resigned BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (nse_symbol, fiscal_year)
);

CREATE TABLE cash_vintage_cohorts (
    nse_symbol VARCHAR(25) REFERENCES companies(nse_symbol) ON DELETE CASCADE,
    origin_fiscal_year INTEGER NOT NULL,
    evaluated_fiscal_year INTEGER NOT NULL,
    initial_gap NUMERIC(15,2) NOT NULL,
    remaining_uncollected NUMERIC(15,2) NOT NULL,
    cohort_age_years INTEGER NOT NULL,
    recovery_probability NUMERIC(4,2) NOT NULL,
    PRIMARY KEY (nse_symbol, origin_fiscal_year, evaluated_fiscal_year)
);

CREATE TABLE forward_guidance (
    id SERIAL PRIMARY KEY,
    nse_symbol VARCHAR(25) REFERENCES companies(nse_symbol) ON DELETE CASCADE,
    filing_date DATE NOT NULL,
    source_type VARCHAR(30),
    order_book_status TEXT,
    capacity_utilization_pct NUMERIC(5,2),
    capex_timeline_summary TEXT,
    margin_outlook TEXT,
    say_vs_do_multiplier NUMERIC(4,2) DEFAULT 1.00,
    guidance_score NUMERIC(5,2),
    pdf_url TEXT,
    embedding vector(384),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE news_macro_events (
    id SERIAL PRIMARY KEY,
    published_at TIMESTAMPTZ NOT NULL,
    source VARCHAR(30),
    event_tier VARCHAR(25),
    matched_symbols VARCHAR(25)[],
    headline TEXT NOT NULL,
    full_text TEXT,
    url_hash VARCHAR(64) UNIQUE,
    sentiment_score NUMERIC(4,3),
    embedding vector(384)
);

CREATE TABLE top_10_rankings (
    run_date DATE NOT NULL,
    cap_tier VARCHAR(15) NOT NULL,
    rank INTEGER NOT NULL,
    nse_symbol VARCHAR(25) REFERENCES companies(nse_symbol) ON DELETE CASCADE,
    composite_score NUMERIC(5,2) NOT NULL,
    multi_horizon_cash_score NUMERIC(5,2),
    vintage_health_score NUMERIC(5,2),
    valuation_flow_score NUMERIC(5,2),
    forward_drishti_score NUMERIC(5,2),
    news_catalyst_score NUMERIC(5,2),
    PRIMARY KEY (run_date, cap_tier, rank)
);

CREATE INDEX idx_guidance_embedding ON forward_guidance USING ivfflat (embedding vector_cosine_ops) WITH (lists = 50);
CREATE INDEX idx_news_embedding ON news_macro_events USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
