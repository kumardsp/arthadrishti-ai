import logging
from collections import defaultdict
from datetime import date

from sqlalchemy import text

from src.core.cash_engine import AnnualFinancialRecord, CompanyAnalysisInput
from src.core.db import engine
from src.core.ranker import SegregatedCapRanker

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def fetch_company_inputs_from_db() -> list[CompanyAnalysisInput]:
    inputs = []
    with engine.connect() as conn:
        companies = conn.execute(text("""
            SELECT nse_symbol, company_name, cap_tier, is_financial_sector
            FROM companies
            WHERE cap_tier IN ('LARGE_CAP', 'MID_CAP', 'SMALL_CAP')
            ORDER BY mcap_rank ASC
        """)).fetchall()

        # Bulk fetch all annual financials
        all_fins = conn.execute(text("""
            SELECT nse_symbol, fiscal_year, COALESCE(revenue, 0), COALESCE(gross_profit, 0),
                   COALESCE(pat, 0), cfo, COALESCE(capex, 0),
                   COALESCE(total_debt, 0), COALESCE(shareholder_equity, 1),
                   COALESCE(interest_paid, 0), COALESCE(promoter_pledge_pct, 0),
                   COALESCE(auditor_resigned, FALSE)
            FROM annual_financials
            ORDER BY nse_symbol, fiscal_year ASC
        """)).fetchall()

        fin_by_sym = defaultdict(list)
        for r in all_fins:
            fin_by_sym[r[0]].append(
                AnnualFinancialRecord(
                    fiscal_year=r[1], revenue=float(r[2]), gross_profit=float(r[3]),
                    pat=float(r[4]), cfo=float(r[5]), capex=float(r[6]),
                    total_debt=float(r[7]), shareholder_equity=float(r[8]),
                    interest_paid=float(r[9]), promoter_pledge_pct=float(r[10]),
                    auditor_resigned=bool(r[11]),
                )
            )

        # Bulk fetch 30-day news sentiment per symbol
        news_rows = conn.execute(text("""
            SELECT sym, COALESCE(AVG(sentiment_score), 0.0)
            FROM news_macro_events, UNNEST(matched_symbols) AS sym
            WHERE published_at >= NOW() - INTERVAL '30 days'
            GROUP BY sym
        """)).fetchall()
        news_by_sym = {r[0]: float(r[1]) for r in news_rows}

        # Bulk fetch latest forward guidance per symbol
        guid_rows = conn.execute(text("""
            SELECT DISTINCT ON (nse_symbol) nse_symbol, guidance_score, say_vs_do_multiplier
            FROM forward_guidance
            ORDER BY nse_symbol, filing_date DESC
        """)).fetchall()
        guid_by_sym = {
            r[0]: (
                float(r[1]) if r[1] is not None else 65.0,
                float(r[2]) if r[2] is not None else 1.0,
            )
            for r in guid_rows
        }

        for sym, name, cap_tier, is_fin in companies:
            history = fin_by_sym.get(sym, [])
            if len(history) < 3:
                continue

            guidance_score, say_vs_do = guid_by_sym.get(sym, (65.0, 1.0))

            # Deterministic FCF-based valuation & balance-sheet quality proxy (0-100)
            latest = history[-1]
            fcf = latest.cfo - latest.capex
            fcf_margin = (fcf / max(latest.revenue, 1.0)) * 100.0
            val_flow_score = min(100.0, max(35.0, 55.0 + fcf_margin * 1.5))

            inputs.append(
                CompanyAnalysisInput(
                    nse_symbol=sym,
                    company_name=name,
                    cap_tier=cap_tier,
                    is_financial_sector=bool(is_fin),
                    history=history,
                    valuation_flow_score=round(val_flow_score, 2),
                    forward_guidance_score=guidance_score,
                    say_vs_do_multiplier=say_vs_do,
                    news_sentiment_index=news_by_sym.get(sym, 0.0),
                )
            )
    return inputs


def run_and_persist_rankings():
    company_inputs = fetch_company_inputs_from_db()
    logger.info(f"Loaded {len(company_inputs)} eligible companies with >=3 years of cash flow history.")
    ranker = SegregatedCapRanker()
    leaderboards = ranker.generate_top_10_by_tier(company_inputs)
    today = date.today()

    upsert_sql = text("""
        INSERT INTO top_10_rankings (
            run_date, cap_tier, rank, nse_symbol, composite_score,
            multi_horizon_cash_score, vintage_health_score,
            valuation_flow_score, forward_drishti_score, news_catalyst_score
        )
        VALUES (:dt, :tier, :rk, :sym, :comp, :cash, :vint, :val, :guid, :news)
        ON CONFLICT (run_date, cap_tier, rank) DO UPDATE SET
            nse_symbol = EXCLUDED.nse_symbol,
            composite_score = EXCLUDED.composite_score,
            multi_horizon_cash_score = EXCLUDED.multi_horizon_cash_score,
            vintage_health_score = EXCLUDED.vintage_health_score,
            valuation_flow_score = EXCLUDED.valuation_flow_score,
            forward_drishti_score = EXCLUDED.forward_drishti_score,
            news_catalyst_score = EXCLUDED.news_catalyst_score;
    """)

    with engine.begin() as conn:
        for tier, items in leaderboards.items():
            print(f"\n==================== {tier} — TOP {len(items)} ====================")
            for item in items:
                p = item["pillar_scores"]
                print(
                    f"#{item['rank']:<2} {item['nse_symbol']:<12} | "
                    f"Score: {item['composite_score']:5.1f} | "
                    f"BankCash: {p['1_multi_horizon_cash']:5.1f} (Vintage: {item['vintage_health_score']:5.1f}%) | "
                    f"Val/Flow: {p['2_valuation_and_flow']:5.1f} | "
                    f"Drishti: {p['3_forward_drishti']:5.1f} | "
                    f"News: {p['4_news_and_policy']:5.1f}"
                )
                conn.execute(upsert_sql, {
                    "dt": today,
                    "tier": tier,
                    "rk": item["rank"],
                    "sym": item["nse_symbol"],
                    "comp": item["composite_score"],
                    "cash": p["1_multi_horizon_cash"],
                    "vint": item["vintage_health_score"],
                    "val": p["2_valuation_and_flow"],
                    "guid": p["3_forward_drishti"],
                    "news": p["4_news_and_policy"],
                })


if __name__ == "__main__":
    run_and_persist_rankings()
