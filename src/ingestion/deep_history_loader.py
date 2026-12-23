import logging
import time

import pandas as pd
import requests
from bs4 import BeautifulSoup
from sqlalchemy import text

from src.core.cash_engine import AnnualFinancialRecord
from src.core.db import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Accept-Language": "en-US,en;q=0.9",
}

def _parse_section_table(soup: BeautifulSoup, section_id: str) -> pd.DataFrame:
    """Extracts a multi-year financial table (P&L, Balance Sheet, Cash Flow) by HTML section ID."""
    section = soup.find("section", {"id": section_id})
    if not section:
        return pd.DataFrame()

    table = section.find("table", {"class": "data-table"})
    if not table:
        return pd.DataFrame()

    headers = [th.get_text(strip=True) for th in table.find("thead").find_all("th")]
    rows = []
    for tr in table.find("tbody").find_all("tr"):
        cols = [td.get_text(strip=True).replace(",", "").replace("%", "") for td in tr.find_all("td")]
        if len(cols) == len(headers):
            rows.append(cols)

    df = pd.DataFrame(rows, columns=headers)
    if df.empty:
        return df

    df = df.rename(columns={df.columns[0]: "Metric"})
    df["Metric"] = df["Metric"].str.replace("+", "", regex=False).str.strip()
    df = df.set_index("Metric")
    return df

def _extract_year_value(df: pd.DataFrame, metric_candidates: list, col_name: str) -> float:
    for m in metric_candidates:
        if m in df.index and col_name in df.columns:
            raw = str(df.loc[m, col_name]).strip()
            try:
                return float(raw)
            except ValueError:
                continue
    return 0.0

def backfill_deep_history(nse_symbol: str):
    """
    Pulls 12+ years of standardized Indian annual financial statements (INR Crores)
    and persists both annual_financials and annual cash_vintage_cohorts into PostgreSQL.
    """
    urls = [
        f"https://screener.in/company/{nse_symbol}/consolidated/",
        f"https://screener.in/company/{nse_symbol}/",
    ]

    soup = None
    for url in urls:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            candidate = BeautifulSoup(resp.text, "lxml")
            cf_check = _parse_section_table(candidate, "cash-flow")
            if not cf_check.empty and len(cf_check.columns) >= 5:
                soup = candidate
                break

    if soup is None:
        logger.warning(f"[{nse_symbol}] Could not retrieve multi-decade archive tables.")
        return

    pnl_df = _parse_section_table(soup, "profit-loss")
    bs_df = _parse_section_table(soup, "balance-sheet")
    cf_df = _parse_section_table(soup, "cash-flow")

    if cf_df.empty:
        return

    # Filter columns like 'Mar 2015', 'Mar 2016', ..., 'Mar 2026' (exclude 'TTM')
    valid_months = ("Mar ", "Dec ", "Jun ", "Sep ")
    year_cols = [c for c in cf_df.columns if c.startswith(valid_months) and c.split()[-1].isdigit()]
    if not year_cols:
        logger.warning(f"[{nse_symbol}] No completed fiscal year columns found; skipping.")
        return

    upsert_fin_sql = text("""
        INSERT INTO annual_financials (
            nse_symbol, fiscal_year, revenue, ebitda, pat,
            cfo, capex, total_debt, shareholder_equity, interest_paid
        )
        VALUES (
            :sym, :fy, :rev, :ebitda, :pat,
            :cfo, :capex, :debt, :eq, :interest
        )
        ON CONFLICT (nse_symbol, fiscal_year) DO UPDATE SET
            revenue = EXCLUDED.revenue,
            ebitda = EXCLUDED.ebitda,
            pat = EXCLUDED.pat,
            cfo = EXCLUDED.cfo,
            capex = EXCLUDED.capex,
            total_debt = EXCLUDED.total_debt,
            shareholder_equity = EXCLUDED.shareholder_equity,
            interest_paid = EXCLUDED.interest_paid;
    """)

    records_for_vintage = []
    with engine.begin() as conn:
        for col in year_cols:
            fy = int(col.split()[-1])
            cfo = _extract_year_value(cf_df, ["Cash from Operating Activity"], col)
            # Investing cash outflow is typically negative; take absolute value for CapEx proxy
            inv_cf = _extract_year_value(cf_df, ["Cash from Investing Activity"], col)
            capex = abs(inv_cf) if inv_cf < 0 else 0.0

            rev = _extract_year_value(pnl_df, ["Sales", "Revenue"], col)
            ebitda = _extract_year_value(pnl_df, ["Operating Profit", "Financing Profit"], col)
            pat = _extract_year_value(pnl_df, ["Net Profit"], col)
            interest = _extract_year_value(pnl_df, ["Interest"], col)

            debt = _extract_year_value(bs_df, ["Borrowings"], col)
            eq_cap = _extract_year_value(bs_df, ["Equity Capital"], col)
            reserves = _extract_year_value(bs_df, ["Reserves"], col)
            equity = eq_cap + reserves

            conn.execute(upsert_fin_sql, {
                "sym": nse_symbol,
                "fy": fy,
                "rev": round(rev, 2),
                "ebitda": round(ebitda, 2),
                "pat": round(pat, 2),
                "cfo": round(cfo, 2),
                "capex": round(capex, 2),
                "debt": round(debt, 2),
                "eq": round(equity, 2),
                "interest": round(interest, 2),
            })

            records_for_vintage.append(
                AnnualFinancialRecord(
                    fiscal_year=fy,
                    revenue=rev,
                    gross_profit=0.0,
                    pat=pat,
                    cfo=cfo,
                    capex=capex,
                    total_debt=debt,
                    shareholder_equity=equity,
                    interest_paid=interest,
                )
            )

    # Persist Annual Cash Vintage Cohorts into cash_vintage_cohorts
    if records_for_vintage:
        _persist_vintage_cohorts(nse_symbol, sorted(records_for_vintage, key=lambda r: r.fiscal_year))

    logger.info(f"[{nse_symbol}] Backfilled {len(year_cols)} fiscal years ({year_cols[0]} -> {year_cols[-1]}) into PostgreSQL.")

def _persist_vintage_cohorts(nse_symbol: str, history: list[AnnualFinancialRecord]):
    cohorts = []
    for rec in history:
        gap = rec.pat - rec.cfo
        if gap > 0:
            cohorts.append({"year": rec.fiscal_year, "initial": gap, "uncollected": gap})
        elif gap < 0 and cohorts:
            surplus = abs(gap)
            for c in cohorts:
                if surplus <= 0:
                    break
                cured = min(c["uncollected"], surplus)
                c["uncollected"] -= cured
                surplus -= cured

    latest_fy = history[-1].fiscal_year
    upsert_vintage_sql = text("""
        INSERT INTO cash_vintage_cohorts (
            nse_symbol, origin_fiscal_year, evaluated_fiscal_year,
            initial_gap, remaining_uncollected, cohort_age_years, recovery_probability
        )
        VALUES (:sym, :orig_fy, :eval_fy, :init_gap, :rem, :age, :prob)
        ON CONFLICT (nse_symbol, origin_fiscal_year, evaluated_fiscal_year) DO UPDATE SET
            remaining_uncollected = EXCLUDED.remaining_uncollected,
            cohort_age_years = EXCLUDED.cohort_age_years,
            recovery_probability = EXCLUDED.recovery_probability;
    """)

    with engine.begin() as conn:
        for c in cohorts:
            age = latest_fy - c["year"]
            prob = 0.70 if age == 0 else (0.30 if age == 1 else 0.00)
            conn.execute(upsert_vintage_sql, {
                "sym": nse_symbol,
                "orig_fy": c["year"],
                "eval_fy": latest_fy,
                "init_gap": round(c["initial"], 2),
                "rem": round(c["uncollected"], 2),
                "age": age,
                "prob": prob,
            })

def backfill_all_registered_companies():
    with engine.connect() as conn:
        symbols = [
            r[0]
            for r in conn.execute(
                text("""
                    SELECT c.nse_symbol
                    FROM companies c
                    LEFT JOIN annual_financials af ON c.nse_symbol = af.nse_symbol
                    GROUP BY c.nse_symbol, c.mcap_rank
                    HAVING COUNT(af.fiscal_year) < 10
                    ORDER BY c.mcap_rank ASC NULLS LAST
                """)
            ).fetchall()
        ]

    for sym in symbols:
        try:
            backfill_deep_history(sym)
            time.sleep(1.5)  # Polite rate-limit delay
        except (requests.RequestException, ValueError, RuntimeError, OSError) as exc:
            logger.error(f"[{sym}] Deep history backfill failed: {exc}")

if __name__ == "__main__":
    backfill_all_registered_companies()
