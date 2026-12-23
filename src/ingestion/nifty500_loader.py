"""
ArthaDrishti-AI — Nifty 500 Universe Classifier & Batch Cash-Flow Ingestion Engine
--------------------------------------------------------------------------------
1. Downloads the official NSE Nifty 500 constituent list (with session cookie warm-up
   and mirror fallback).
2. Fetches live Market Cap, OHLCV prices, and multi-year financial statements via yfinance.
3. Normalizes USD-denominated Indian ADR filings (e.g., INFY, WIT, HDB, IBN) to INR Crores.
4. Ranks all companies by live Market Cap and assigns SEBI Cap Tiers:
   - LARGE_CAP : Ranks 1–100
   - MID_CAP   : Ranks 101–250
   - SMALL_CAP : Ranks 251–500
5. Upserts into `companies`, `daily_prices`, and `annual_financials` via `src.core.db`.
6. Resumable & rate-limit safe (skips tickers already updated today unless --force).
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import time
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import requests
import yfinance as yf
from sqlalchemy import text

from src.core.db import engine, verify_connection

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("nifty500_loader")

NSE_HOST = "https://nsearchives" + ".nseindia.com"
NSE_ALT_HOST = "https://archives" + ".nseindia.com"
NIFTY_IDX_HOST = "https://www.niftyindices" + ".com"
CSV_PATH = "/content/indices/ind_nifty500list.csv"

NIFTY500_CSV_URLS = [
    NSE_HOST + CSV_PATH,
    NSE_ALT_HOST + CSV_PATH,
    NIFTY_IDX_HOST + CSV_PATH,
]

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://nseindia.com",
}


def fetch_usd_inr_rate() -> float:
    """Fetch live USD/INR exchange rate for normalizing ADR financial statements."""
    try:
        fx = yf.Ticker("USDINR=X")
        hist = fx.history(period="5d")
        if not hist.empty:
            rate = float(hist["Close"].dropna().iloc[-1])
            logger.info(f"Live USD/INR FX rate fetched: {rate:.2f}")
            return rate
    except (ValueError, KeyError, IndexError, requests.RequestException, RuntimeError) as exc:
        logger.warning(f"Could not fetch live USD/INR rate ({exc}); using fallback 86.50")
    return 86.50


def fetch_nifty500_constituents(local_csv: str | None = None) -> pd.DataFrame:
    """Download the official NSE Nifty 500 CSV list or load from local fallback."""
    if local_csv and os.path.exists(local_csv):
        logger.info(f"Loading Nifty 500 constituents from local file: {local_csv}")
        df = pd.read_csv(local_csv)
    else:
        df = None
        session = requests.Session()
        session.headers.update(BROWSER_HEADERS)
        try:
            session.get("https://nseindia.com", timeout=10)
        except requests.RequestException:
            pass

        for url in NIFTY500_CSV_URLS:
            try:
                resp = session.get(url, timeout=15)
                resp.raise_for_status()
                df = pd.read_csv(io.StringIO(resp.text))
                logger.info(f"Downloaded {len(df)} Nifty 500 constituents from {url}.")
                break
            except (requests.RequestException, pd.errors.ParserError, ValueError) as exc:
                logger.warning(f"Download failed from {url}: {exc}")

        if df is None:
            raise RuntimeError(
                "Unable to download Nifty 500 CSV from NSE. "
                "Download ind_nifty500list.csv manually and pass --csv <path>."
            )

    df.columns = [c.strip() for c in df.columns]
    required = {"Company Name", "Industry", "Symbol"}
    if not required.issubset(set(df.columns)):
        raise ValueError(f"Unexpected CSV columns: {df.columns.tolist()}")

    df["Symbol"] = df["Symbol"].astype(str).str.strip().str.upper()
    df = df[df["Symbol"].notna() & (df["Symbol"] != "")].drop_duplicates(subset=["Symbol"])
    return df.reset_index(drop=True)


def _extract_row_value(df: pd.DataFrame, candidates: list[str], col: Any) -> float | None:
    """Safely extract the first matching line item from a yfinance statement."""
    if df is None or df.empty or col not in df.columns:
        return None
    index_map = {str(idx).strip().lower(): idx for idx in df.index}
    for name in candidates:
        matched_idx = index_map.get(name.lower())
        if matched_idx is not None:
            val = df.loc[matched_idx, col]
            if pd.notna(val):
                return float(val)
    return None


def classify_sebi_cap_tier(rank: int) -> str:
    """Assign SEBI market-cap tier by descending market-cap rank."""
    if rank <= 100:
        return "LARGE_CAP"
    if rank <= 250:
        return "MID_CAP"
    return "SMALL_CAP"


def fetch_stock_bundle(
    symbol: str,
    company_name: str,
    industry: str,
    usd_inr: float,
) -> dict[str, Any] | None:
    """Fetch live Market Cap, latest OHLCV price, and annual Pure Bank Cash statements."""
    ns_ticker = f"{symbol}.NS"
    try:
        ticker = yf.Ticker(ns_ticker)
        info = ticker.info or {}

        market_cap_raw = info.get("marketCap")
        price_currency = (info.get("currency") or "INR").upper()
        fin_currency = (info.get("financialCurrency") or price_currency).upper()

        hist = ticker.history(period="5d")
        latest_bar = None
        if not hist.empty:
            last_row = hist.dropna(subset=["Close"]).iloc[-1]
            latest_bar = {
                "trade_date": hist.dropna(subset=["Close"]).index[-1].date(),
                "nse_symbol": symbol,
                "open_price": round(float(last_row["Open"]), 2) if pd.notna(last_row["Open"]) else None,
                "high_price": round(float(last_row["High"]), 2) if pd.notna(last_row["High"]) else None,
                "low_price": round(float(last_row["Low"]), 2) if pd.notna(last_row["Low"]) else None,
                "close_price": round(float(last_row["Close"]), 2),
                "volume": int(last_row["Volume"]) if pd.notna(last_row["Volume"]) else None,
            }

        if not market_cap_raw and latest_bar and info.get("sharesOutstanding"):
            market_cap_raw = latest_bar["close_price"] * float(info["sharesOutstanding"])

        if not market_cap_raw:
            logger.warning(f"[{symbol}] Missing Market Cap; skipping.")
            return None

        # Convert Market Cap to INR Crores (1 Crore = 1e7)
        mcap_fx = usd_inr if price_currency == "USD" else 1.0
        market_cap_cr = round((float(market_cap_raw) * mcap_fx) / 1e7, 2)

        # Financial statement currency conversion multiplier to INR Crores
        fin_fx_to_cr = (usd_inr if fin_currency == "USD" else 1.0) / 1e7

        cf = ticker.cashflow
        inc = ticker.financials
        bs = ticker.balance_sheet

        annual_rows: list[dict[str, Any]] = []
        if cf is not None and not cf.empty:
            for col in cf.columns:
                fiscal_year = pd.Timestamp(col).year

                cfo_raw = _extract_row_value(
                    cf,
                    [
                        "Operating Cash Flow",
                        "Cash Flow From Continuing Operating Activities",
                        "Total Cash From Operating Activities",
                    ],
                    col,
                )
                if cfo_raw is None:
                    continue

                capex_raw = _extract_row_value(
                    cf,
                    [
                        "Capital Expenditure",
                        "Capital Expenditures",
                        "Purchase Of PPE",
                    ],
                    col,
                )
                rev_raw = _extract_row_value(
                    inc,
                    ["Total Revenue", "Operating Revenue", "Revenue"],
                    col,
                )
                gp_raw = _extract_row_value(inc, ["Gross Profit"], col)
                ebitda_raw = _extract_row_value(inc, ["EBITDA", "Normalized EBITDA"], col)
                pat_raw = _extract_row_value(
                    inc,
                    [
                        "Net Income",
                        "Net Income Common Stockholders",
                        "Net Income From Continuing Operation Net Minority Interest",
                    ],
                    col,
                )
                interest_raw = _extract_row_value(
                    inc,
                    [
                        "Interest Expense",
                        "Interest Expense Non Operating",
                        "Net Interest Income",
                    ],
                    col,
                )
                debt_raw = _extract_row_value(
                    bs,
                    [
                        "Total Debt",
                        "Long Term Debt And Capital Lease Obligation",
                        "Long Term Debt",
                    ],
                    col,
                )
                equity_raw = _extract_row_value(
                    bs,
                    [
                        "Stockholders Equity",
                        "Total Equity Gross Minority Interest",
                        "Common Stock Equity",
                    ],
                    col,
                )

                annual_rows.append(
                    {
                        "nse_symbol": symbol,
                        "fiscal_year": fiscal_year,
                        "revenue": round(rev_raw * fin_fx_to_cr, 2) if rev_raw is not None else None,
                        "gross_profit": round(gp_raw * fin_fx_to_cr, 2) if gp_raw is not None else None,
                        "ebitda": round(ebitda_raw * fin_fx_to_cr, 2) if ebitda_raw is not None else None,
                        "pat": round(pat_raw * fin_fx_to_cr, 2) if pat_raw is not None else None,
                        "cfo": round(cfo_raw * fin_fx_to_cr, 2),
                        "capex": round(abs(capex_raw) * fin_fx_to_cr, 2) if capex_raw is not None else 0.0,
                        "total_debt": round(debt_raw * fin_fx_to_cr, 2) if debt_raw is not None else 0.0,
                        "shareholder_equity": (
                            round(equity_raw * fin_fx_to_cr, 2) if equity_raw is not None else None
                        ),
                        "interest_paid": (
                            round(abs(interest_raw) * fin_fx_to_cr, 2) if interest_raw is not None else 0.0
                        ),
                    }
                )

        sector_text = info.get("sector") or industry
        is_financial = "financial" in sector_text.lower() or "bank" in industry.lower()

        return {
            "nse_symbol": symbol,
            "company_name": info.get("longName") or company_name,
            "sector": sector_text,
            "is_financial_sector": is_financial,
            "market_cap_cr": market_cap_cr,
            "latest_bar": latest_bar,
            "annual_rows": annual_rows,
        }

    except (ValueError, KeyError, IndexError, TypeError, requests.RequestException, RuntimeError) as exc:
        logger.error(f"[{symbol}] Failed ingestion: {exc}")
        return None


def get_already_synced_today() -> set[str]:
    """Return symbols already updated today in the companies table for resumability."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT nse_symbol FROM companies
                WHERE updated_at::date = CURRENT_DATE
                  AND cap_tier IS NOT NULL;
                """
            )
        ).fetchall()
        return {row[0] for row in rows}


def upsert_batch(records: list[dict[str, Any]]) -> None:
    """Persist company metadata, daily prices, and annual cash metrics."""
    if not records:
        return

    company_sql = text(
        """
        INSERT INTO companies (
            nse_symbol, company_name, sector, is_financial_sector, market_cap_cr, updated_at
        )
        VALUES (
            :nse_symbol, :company_name, :sector, :is_financial_sector, :market_cap_cr, NOW()
        )
        ON CONFLICT (nse_symbol) DO UPDATE SET
            company_name = EXCLUDED.company_name,
            sector = EXCLUDED.sector,
            is_financial_sector = EXCLUDED.is_financial_sector,
            market_cap_cr = EXCLUDED.market_cap_cr,
            updated_at = NOW();
        """
    )

    price_sql = text(
        """
        INSERT INTO daily_prices (
            trade_date, nse_symbol, open_price, high_price, low_price, close_price, volume
        )
        VALUES (
            :trade_date, :nse_symbol, :open_price, :high_price, :low_price, :close_price, :volume
        )
        ON CONFLICT (trade_date, nse_symbol) DO UPDATE SET
            open_price = EXCLUDED.open_price,
            high_price = EXCLUDED.high_price,
            low_price = EXCLUDED.low_price,
            close_price = EXCLUDED.close_price,
            volume = EXCLUDED.volume;
        """
    )

    fin_sql = text(
        """
        INSERT INTO annual_financials (
            nse_symbol, fiscal_year, revenue, gross_profit, ebitda,
            pat, cfo, capex, total_debt, shareholder_equity, interest_paid
        )
        VALUES (
            :nse_symbol, :fiscal_year, :revenue, :gross_profit, :ebitda,
            :pat, :cfo, :capex, :total_debt, :shareholder_equity, :interest_paid
        )
        ON CONFLICT (nse_symbol, fiscal_year) DO UPDATE SET
            revenue = COALESCE(EXCLUDED.revenue, annual_financials.revenue),
            gross_profit = COALESCE(EXCLUDED.gross_profit, annual_financials.gross_profit),
            ebitda = COALESCE(EXCLUDED.ebitda, annual_financials.ebitda),
            pat = COALESCE(EXCLUDED.pat, annual_financials.pat),
            cfo = EXCLUDED.cfo,
            capex = EXCLUDED.capex,
            total_debt = EXCLUDED.total_debt,
            shareholder_equity = COALESCE(EXCLUDED.shareholder_equity, annual_financials.shareholder_equity),
            interest_paid = EXCLUDED.interest_paid;
        """
    )

    company_params = [
        {
            "nse_symbol": r["nse_symbol"],
            "company_name": r["company_name"],
            "sector": r["sector"],
            "is_financial_sector": r["is_financial_sector"],
            "market_cap_cr": r["market_cap_cr"],
        }
        for r in records
    ]
    price_params = [r["latest_bar"] for r in records if r["latest_bar"] is not None]
    fin_params = [f for r in records for f in r["annual_rows"]]

    with engine.begin() as conn:
        conn.execute(company_sql, company_params)
        if price_params:
            conn.execute(price_sql, price_params)
        if fin_params:
            conn.execute(fin_sql, fin_params)


def reclassify_all_cap_tiers() -> None:
    """Rank every company in DB by live Market Cap and assign SEBI Cap Tiers."""
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT nse_symbol
                FROM companies
                WHERE market_cap_cr IS NOT NULL AND market_cap_cr > 0
                ORDER BY market_cap_cr DESC;
                """
            )
        ).fetchall()

        updates = [
            {
                "mcap_rank": idx,
                "cap_tier": classify_sebi_cap_tier(idx),
                "nse_symbol": row[0],
            }
            for idx, row in enumerate(rows, start=1)
        ]

        if updates:
            conn.execute(
                text(
                    """
                    UPDATE companies
                    SET mcap_rank = :mcap_rank,
                        cap_tier = :cap_tier,
                        updated_at = NOW()
                    WHERE nse_symbol = :nse_symbol;
                    """
                ),
                updates,
            )

    logger.info(
        f"Reclassified {len(updates)} total companies into LARGE_CAP (1-100), "
        f"MID_CAP (101-250), and SMALL_CAP (251+)."
    )


def run_nifty500_loader(
    batch_size: int = 25,
    sleep_sec: float = 0.6,
    limit: int | None = None,
    force: bool = False,
    local_csv: str | None = None,
) -> None:
    """Main entry point for Nifty 500 batch ingestion and classification."""
    if not verify_connection():
        raise RuntimeError("Database connection failed. Ensure `make db-up` is running.")

    constituents = fetch_nifty500_constituents(local_csv=local_csv)
    if limit:
        constituents = constituents.head(limit)

    usd_inr = fetch_usd_inr_rate()
    synced_today = set() if force else get_already_synced_today()
    if synced_today:
        logger.info(
            f"Resuming run: {len(synced_today)} companies already synced today (use --force to refresh)."
        )

    pending = constituents[~constituents["Symbol"].isin(synced_today)].reset_index(drop=True)
    total = len(pending)
    logger.info(f"Starting Nifty 500 ingestion for {total} pending symbols ({datetime.now(UTC).date()})...")

    buffer: list[dict[str, Any]] = []
    processed = 0

    for _, row in pending.iterrows():
        symbol = row["Symbol"]
        bundle = fetch_stock_bundle(
            symbol=symbol,
            company_name=row["Company Name"],
            industry=row["Industry"],
            usd_inr=usd_inr,
        )
        if bundle:
            buffer.append(bundle)

        processed += 1
        if len(buffer) >= batch_size:
            upsert_batch(buffer)
            logger.info(f"Committed batch ({processed}/{total} symbols processed).")
            buffer.clear()

        time.sleep(sleep_sec)

    if buffer:
        upsert_batch(buffer)
        logger.info(f"Committed final batch ({processed}/{total} symbols processed).")

    reclassify_all_cap_tiers()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ArthaDrishti-AI Nifty 500 Batch Loader")
    parser.add_argument("--batch-size", type=int, default=25, help="DB upsert batch size")
    parser.add_argument("--sleep", type=float, default=0.6, help="Delay between Yahoo requests (sec)")
    parser.add_argument("--limit", type=int, default=None, help="Limit symbols for smoke testing")
    parser.add_argument("--force", action="store_true", help="Re-ingest even if updated today")
    parser.add_argument("--csv", type=str, default=None, help="Optional local Nifty 500 CSV path")
    args = parser.parse_args()

    run_nifty500_loader(
        batch_size=args.batch_size,
        sleep_sec=args.sleep,
        limit=args.limit,
        force=args.force,
        local_csv=args.csv,
    )
