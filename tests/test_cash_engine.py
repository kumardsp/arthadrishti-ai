from src.core.cash_engine import (
    AnnualFinancialRecord,
    ArthaDrishtiCashEngine,
    CompanyAnalysisInput,
)
from src.core.ranker import SegregatedCapRanker


def _build_history(years=10, cfo_growth=0.18, cfo_to_pat=1.05, pledge=0.0, debt=50.0):
    records = []
    base_cfo = 100.0
    for i in range(years):
        fy = 2026 - (years - 1 - i)
        cfo = base_cfo * ((1 + cfo_growth) ** i)
        pat = cfo / cfo_to_pat
        records.append(
            AnnualFinancialRecord(
                fiscal_year=fy,
                revenue=cfo * 5,
                gross_profit=cfo * 2.5,
                pat=pat,
                cfo=cfo,
                capex=cfo * 0.25,
                total_debt=debt,
                shareholder_equity=500.0 + (i * 80),
                interest_paid=5.0,
                promoter_pledge_pct=pledge,
            )
        )
    return records

def test_pure_bank_cash_compounder_scores_high():
    engine = ArthaDrishtiCashEngine()
    comp = CompanyAnalysisInput(
        nse_symbol="POLYCAB",
        company_name="Polycab India Ltd",
        cap_tier="MID_CAP",
        is_financial_sector=False,
        history=_build_history(years=10, cfo_growth=0.20, cfo_to_pat=1.05),
        valuation_flow_score=82.0,
        forward_guidance_score=85.0,
        say_vs_do_multiplier=1.05,
        news_sentiment_index=0.60,
    )
    res = engine.evaluate_company(comp)
    assert res["eligible"] is True
    assert res["vintage_health_score"] == 100.0
    assert res["horizon_breakdown"]["5Y"] is not None
    assert res["horizon_breakdown"]["10Y"] is not None
    assert res["horizon_breakdown"]["15Y"] is None
    assert res["composite_score"] > 80.0

def test_annual_cash_vintage_aging_penalizes_uncollected_profits():
    engine = ArthaDrishtiCashEngine()
    leaky_history = _build_history(years=5, cfo_growth=0.05, cfo_to_pat=0.40)
    vintage = engine.compute_annual_cash_vintage(leaky_history)
    assert vintage["vintage_health_score"] < 55.0
    assert vintage["aging_weighted_cash_leak"] > 0

def test_governance_gatekeeper_disqualifies_high_pledge():
    engine = ArthaDrishtiCashEngine()
    risky_comp = CompanyAnalysisInput(
        nse_symbol="PLEDGEDCO",
        company_name="High Pledge Smallcap Ltd",
        cap_tier="SMALL_CAP",
        is_financial_sector=False,
        history=_build_history(years=5, pledge=18.5),
        valuation_flow_score=90.0,
        forward_guidance_score=95.0,
        news_sentiment_index=0.90,
    )
    res = engine.evaluate_company(risky_comp)
    assert res["eligible"] is False
    assert res["composite_score"] == 0.0
    assert any("Promoter pledge" in r for r in res["disqualification_reasons"])

def test_segregated_top_10_ranking():
    ranker = SegregatedCapRanker()
    companies = [
        CompanyAnalysisInput("TCS", "TCS", "LARGE_CAP", False, _build_history(20, 0.14), 78, 75, 1.0, 0.4),
        CompanyAnalysisInput("INFY", "Infosys", "LARGE_CAP", False, _build_history(20, 0.12), 75, 72, 1.0, 0.3),
        CompanyAnalysisInput("BEL", "Bharat Electronics", "MID_CAP", False, _build_history(15, 0.19), 84, 88, 1.05, 0.7),
    ]
    boards = ranker.generate_top_10_by_tier(companies)
    assert boards["LARGE_CAP"][0]["nse_symbol"] == "TCS"
    assert boards["LARGE_CAP"][0]["rank"] == 1
    assert boards["MID_CAP"][0]["nse_symbol"] == "BEL"

def test_partial_recovery_leaves_unrecovered_vintage_penalized():
    engine = ArthaDrishtiCashEngine()
    # Year 1: PAT=100, CFO=25 -> ₹75 Cr uncollected gap
    # Year 2: PAT=100, CFO=105 (1.05x) -> cures only ₹5 Cr; ₹70 Cr remains aged (Age 1 -> 70% penalty)
    # Year 3: PAT=100, CFO=105 (1.05x) -> cures ₹5 Cr; ₹65 Cr reaches Age 2 -> 100% permanent loss
    history = [
        AnnualFinancialRecord(2024, 500, 250, pat=100.0, cfo=25.0, capex=10, total_debt=20, shareholder_equity=400, interest_paid=2),
        AnnualFinancialRecord(2025, 520, 260, pat=100.0, cfo=105.0, capex=10, total_debt=20, shareholder_equity=450, interest_paid=2),
        AnnualFinancialRecord(2026, 550, 275, pat=100.0, cfo=105.0, capex=10, total_debt=20, shareholder_equity=500, interest_paid=2),
    ]
    vintage = engine.compute_annual_cash_vintage(history)
    # ₹65 Cr unrecovered at Age 2 (100% loss weight) out of ₹300 Cr total PAT -> ~78.33 score, not 100
    assert vintage["aging_weighted_cash_leak"] == 65.0
    assert vintage["vintage_health_score"] < 80.0
