import io
import logging
import time

import pandas as pd
import requests
import yfinance as yf
from sqlalchemy import text

from src.core.db import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Official NSE & Nifty Indices CSV endpoints (100 Large, 100 Mid, 100 Small Cap)
NSE_HOST = "https://nsearchives" + "about:sanitized"
NIFTY_HOST = "https://www.niftyindices" + ".com/IndexConstituent/"

NSE_INDEX_SOURCES = [
    (
        "LARGE_CAP",
        [
            NSE_HOST + "ind_nifty100list.csv",
            NIFTY_HOST + "ind_nifty100list.csv",
        ],
        1,
        100,
    ),
    (
        "MID_CAP",
        [
            NSE_HOST + "ind_niftymidcap150list.csv",
            NIFTY_HOST + "ind_niftymidcap150list.csv",
        ],
        101,
        100,
    ),
    (
        "SMALL_CAP",
        [
            NSE_HOST + "ind_niftysmallcap250list.csv",
            NIFTY_HOST + "ind_niftysmallcap250list.csv",
        ],
        251,
        100,
    ),
]

FINANCIAL_INDUSTRIES = {"Financial Services"}


def _download_index_csv(session: requests.Session, urls: list[str], headers: dict) -> pd.DataFrame:
    last_exc = None
    for url in urls:
        try:
            resp = session.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            return pd.read_csv(io.StringIO(resp.text))
        except (requests.RequestException, pd.errors.ParserError, ValueError) as exc:
            last_exc = exc
            logger.warning(f"Failed fetching {url}: {exc}. Trying fallback...")
    raise RuntimeError(f"All index CSV endpoints failed: {last_exc}")


def fetch_nse_300_universe() -> list[tuple]:
    """Fetches 100 Large, 100 Mid, and 100 Small Cap constituents directly from NSE CSVs."""
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/csv,text/plain,*/*;q=0.8",
        "Referer": "https://niftyindices.com",
    }
    session = requests.Session()
    universe = []
    seen_symbols = set()

    for cap_tier, urls, start_rank, limit in NSE_INDEX_SOURCES:
        df = _download_index_csv(session, urls, headers)
        df.columns = [c.strip() for c in df.columns]

        # Filter out dummy/test rows if any exist in NSE CSVs
        df = df[df["Symbol"].notna()]
        df = df[~df["Symbol"].str.startswith("DUMMY", na=False)]
        df = df.head(limit).reset_index(drop=True)

        for idx, row in df.iterrows():
            sym = str(row["Symbol"]).strip()
            if sym in seen_symbols:
                continue
            seen_symbols.add(sym)

            name = str(row["Company Name"]).strip()
            sector = str(row.get("Industry", "Diversified")).strip()
            isin = str(row.get("ISIN Code", "")).strip() or None
            is_fin = sector in FINANCIAL_INDUSTRIES
            rank = start_rank + idx
            universe.append((sym, name, sector, isin, is_fin, cap_tier, rank))

    return universe


def seed_segregated_universe() -> list[tuple]:
    """Populates the master companies table with 300 NSE companies (100 per cap tier)."""
    universe = fetch_nse_300_universe()

    upsert_sql = text("""
        INSERT INTO companies (
            nse_symbol, company_name, sector, isin, is_financial_sector,
            cap_tier, mcap_rank, aliases, updated_at
        )
        VALUES (
            :sym, :name, :sector, :isin, :is_fin,
            :tier, :rank, :aliases, NOW()
        )
        ON CONFLICT (nse_symbol) DO UPDATE SET
            company_name = EXCLUDED.company_name,
            sector = EXCLUDED.sector,
            isin = EXCLUDED.isin,
            is_financial_sector = EXCLUDED.is_financial_sector,
            cap_tier = EXCLUDED.cap_tier,
            mcap_rank = EXCLUDED.mcap_rank,
            aliases = EXCLUDED.aliases,
            updated_at = NOW();
    """)

    with engine.begin() as conn:
        for sym, name, sector, isin, is_fin, tier, rank in universe:
            short_alias = (
                name.replace(" Ltd.", "")
                .replace(" Ltd", "")
                .replace(" Limited", "")
                .replace(" (India)", "")
                .strip()
            )
            conn.execute(upsert_sql, {
                "sym": sym,
                "name": name,
                "sector": sector,
                "isin": isin,
                "is_fin": is_fin,
                "tier": tier,
                "rank": rank,
                "aliases": [sym, short_alias],
            })

    logger.info(f"Seeded {len(universe)} segregated Indian companies (100 Large, 100 Mid, 100 Small) into PostgreSQL.")
    return universe


def ingest_historical_financials(nse_symbol: str):
    """
    Pulls available multi-year Cash Flow, Income Statement, and Balance Sheet lines
    and persists them in INR Crores into annual_financials.
    """
    ticker = yf.Ticker(f"{nse_symbol}.NS")
    inc = ticker.income_stmt
    cf = ticker.cashflow
    bs = ticker.balance_sheet

    if inc.empty or cf.empty or bs.empty:
        logger.warning(f"[{nse_symbol}] Missing statements from primary free feed; skipping.")
        return

    fin_curr = ticker.info.get("financialCurrency", "INR")
    fx_mult = 85.5 if fin_curr == "USD" else 1.0
    CRORE = 1e7 / fx_mult  # Normalize both INR and USD-reported Indian ADRs to INR Crores
    records_inserted = 0

    upsert_fin_sql = text("""
        INSERT INTO annual_financials (
            nse_symbol, fiscal_year, revenue, gross_profit, ebitda,
            pat, cfo, capex, total_debt, shareholder_equity, interest_paid
        )
        VALUES (
            :sym, :fy, :rev, :gp, :ebitda,
            :pat, :cfo, :capex, :debt, :eq, :interest
        )
        ON CONFLICT (nse_symbol, fiscal_year) DO UPDATE SET
            revenue = EXCLUDED.revenue,
            gross_profit = EXCLUDED.gross_profit,
            ebitda = EXCLUDED.ebitda,
            pat = EXCLUDED.pat,
            cfo = EXCLUDED.cfo,
            capex = EXCLUDED.capex,
            total_debt = EXCLUDED.total_debt,
            shareholder_equity = EXCLUDED.shareholder_equity,
            interest_paid = EXCLUDED.interest_paid;
    """)

    def _safe_get(df, col_date, keys):
        for k in keys:
            if k in df.index:
                val = df.loc[k, col_date]
                if pd.notna(val):
                    return float(val) / CRORE
        return 0.0

    with engine.begin() as conn:
        for col_date in sorted(cf.columns):
            fy = col_date.year
            cfo = _safe_get(cf, col_date, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
            raw_capex = _safe_get(cf, col_date, ["Capital Expenditure", "Purchase Of PPE"])
            capex = abs(raw_capex)  # Store CapEx as positive cash outflow

            if cfo == 0.0:
                continue

            rev = _safe_get(inc, col_date, ["Total Revenue", "Operating Revenue"])
            gp = _safe_get(inc, col_date, ["Gross Profit"])
            ebitda = _safe_get(inc, col_date, ["EBITDA", "Normalized EBITDA"])
            pat = _safe_get(inc, col_date, ["Net Income", "Net Income Common Stockholders"])
            interest = abs(_safe_get(inc, col_date, ["Interest Expense", "Interest Expense Non Operating"]))

            debt = _safe_get(bs, col_date, ["Total Debt", "Long Term Debt"])
            equity = _safe_get(bs, col_date, ["Stockholders Equity", "Total Equity Gross Minority Interest"])

            conn.execute(upsert_fin_sql, {
                "sym": nse_symbol,
                "fy": fy,
                "rev": round(rev, 2),
                "gp": round(gp, 2),
                "ebitda": round(ebitda, 2),
                "pat": round(pat, 2),
                "cfo": round(cfo, 2),
                "capex": round(capex, 2),
                "debt": round(debt, 2),
                "eq": round(equity, 2),
                "interest": round(interest, 2),
            })
            records_inserted += 1

    logger.info(f"[{nse_symbol}] Persisted {records_inserted} fiscal years of Pure Bank Cash & Balance Sheet data.")


if __name__ == "__main__":
    universe = seed_segregated_universe()
    total = len(universe)
    for idx, (sym, _, _, _, _, tier, _) in enumerate(universe, start=1):
        try:
            logger.info(f"[{idx}/{total}] ({tier}) Fetching financials for {sym}...")
            ingest_historical_financials(sym)
            time.sleep(0.35)
        except (requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
            logger.error(f"[{sym}] Ingestion error: {exc}")

