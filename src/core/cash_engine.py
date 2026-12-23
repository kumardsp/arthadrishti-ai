from dataclasses import dataclass
from typing import ClassVar


@dataclass
class AnnualFinancialRecord:
    fiscal_year: int
    revenue: float
    gross_profit: float
    pat: float
    cfo: float
    capex: float
    total_debt: float
    shareholder_equity: float
    interest_paid: float
    promoter_pledge_pct: float = 0.0
    auditor_resigned: bool = False

@dataclass
class CompanyAnalysisInput:
    nse_symbol: str
    company_name: str
    cap_tier: str               # "LARGE_CAP", "MID_CAP", or "SMALL_CAP"
    is_financial_sector: bool
    history: list[AnnualFinancialRecord]
    valuation_flow_score: float
    forward_guidance_score: float
    say_vs_do_multiplier: float = 1.0
    news_sentiment_index: float = 0.0

class ArthaDrishtiCashEngine:
    CAP_WEIGHTS: ClassVar[dict] = {
        "LARGE_CAP": {"cash": 0.45, "val_flow": 0.25, "guidance": 0.20, "news": 0.10},
        "MID_CAP":   {"cash": 0.50, "val_flow": 0.25, "guidance": 0.15, "news": 0.10},
        "SMALL_CAP": {"cash": 0.55, "val_flow": 0.25, "guidance": 0.15, "news": 0.05},
    }

    HORIZON_WEIGHTS: ClassVar[dict] = {5: 0.40, 10: 0.30, 15: 0.20, 20: 0.10}

    def check_forensic_gatekeepers(self, company: CompanyAnalysisInput) -> dict:
        latest = company.history[-1]
        reasons = []

        if latest.auditor_resigned:
            reasons.append("Statutory auditor resignation flagged")
        if latest.promoter_pledge_pct > 5.0:
            reasons.append(f"Promoter pledge {latest.promoter_pledge_pct:.1f}% exceeds 5.0% ceiling")

        if not company.is_financial_sector:
            d_to_e = latest.total_debt / max(latest.shareholder_equity, 1.0)
            if d_to_e > 0.80:
                reasons.append(f"Debt-to-Equity {d_to_e:.2f} exceeds 0.80 limit")

            if latest.interest_paid > 0:
                cash_icr = latest.cfo / latest.interest_paid
                if cash_icr < 4.0:
                    reasons.append(f"Cash Interest Coverage {cash_icr:.2f}x below 4.0x safety floor")

        return {"passed": len(reasons) == 0, "disqualification_reasons": reasons}

    def compute_annual_cash_vintage(self, history: list[AnnualFinancialRecord]) -> dict:
        cohorts = []
        for rec in history:
            gap = rec.pat - rec.cfo
            if gap > 0:
                cohorts.append({"year": rec.fiscal_year, "uncollected": gap})
            elif gap < 0 and cohorts:
                surplus_cash = abs(gap)
                for cohort in cohorts:
                    if surplus_cash <= 0:
                        break
                    cured = min(cohort["uncollected"], surplus_cash)
                    cohort["uncollected"] -= cured
                    surplus_cash -= cured

        latest_year = history[-1].fiscal_year
        total_pat = sum(max(r.pat, 0.0) for r in history)
        weighted_uncollected_loss = 0.0

        for cohort in cohorts:
            if cohort["uncollected"] <= 0:
                continue
            age = latest_year - cohort["year"]
            loss_weight = 0.30 if age == 0 else (0.70 if age == 1 else 1.00)
            weighted_uncollected_loss += cohort["uncollected"] * loss_weight

        if total_pat <= 0:
            vintage_score = 0.0
        else:
            leakage_ratio = min(1.0, weighted_uncollected_loss / total_pat)
            vintage_score = round((1.0 - leakage_ratio) * 100.0, 2)

        return {
            "vintage_health_score": vintage_score,
            "aging_weighted_cash_leak": round(weighted_uncollected_loss, 2),
        }

    def _compute_cagr(self, start_val: float, end_val: float, years: int) -> float:
        if start_val <= 0 or end_val <= 0 or years <= 0:
            return 0.0
        return ((end_val / start_val) ** (1.0 / years)) - 1.0

    def compute_multi_horizon_cash_score(self, history: list[AnnualFinancialRecord], is_financial: bool) -> dict:
        n_years = len(history)
        horizon_scores = {}
        active_weight_sum = 0.0
        weighted_score_sum = 0.0

        for horizon, weight in self.HORIZON_WEIGHTS.items():
            if n_years < horizon:
                horizon_scores[f"{horizon}Y"] = None
                continue

            window = history[-horizon:]
            cfo_cagr = self._compute_cagr(window[0].cfo, window[-1].cfo, horizon - 1)
            positive_cfo_ratio = sum(1 for r in window if r.cfo > 0) / horizon

            cash_roces = []
            for r in window:
                cap_emp = max(r.shareholder_equity + (0 if is_financial else r.total_debt), 1.0)
                cash_roces.append(r.cfo / cap_emp)
            median_cash_roce = sorted(cash_roces)[len(cash_roces) // 2]

            cagr_pts = min(100.0, max(0.0, (cfo_cagr / 0.20) * 100.0))
            consistency_pts = positive_cfo_ratio * 100.0
            roce_pts = min(100.0, max(0.0, (median_cash_roce / 0.22) * 100.0))

            h_score = (0.45 * cagr_pts) + (0.30 * consistency_pts) + (0.25 * roce_pts)
            horizon_scores[f"{horizon}Y"] = round(h_score, 2)

            weighted_score_sum += h_score * weight
            active_weight_sum += weight

        base_horizon_score = (weighted_score_sum / active_weight_sum) if active_weight_sum > 0 else 0.0
        vintage_data = self.compute_annual_cash_vintage(history)
        final_cash_score = (0.75 * base_horizon_score) + (0.25 * vintage_data["vintage_health_score"])

        return {
            "multi_horizon_cash_score": round(final_cash_score, 2),
            "horizon_breakdown": horizon_scores,
            "vintage_health_score": vintage_data["vintage_health_score"],
            "years_analyzed": n_years,
        }

    def evaluate_company(self, company: CompanyAnalysisInput) -> dict:
        gatekeeper = self.check_forensic_gatekeepers(company)
        cash_metrics = self.compute_multi_horizon_cash_score(company.history, company.is_financial_sector)

        if not gatekeeper["passed"]:
            return {
                "nse_symbol": company.nse_symbol,
                "company_name": company.company_name,
                "cap_tier": company.cap_tier,
                "eligible": False,
                "composite_score": 0.0,
                "disqualification_reasons": gatekeeper["disqualification_reasons"],
                **cash_metrics,
            }

        weights = self.CAP_WEIGHTS[company.cap_tier]
        adjusted_guidance = min(100.0, max(0.0, company.forward_guidance_score * company.say_vs_do_multiplier))
        normalized_news = ((company.news_sentiment_index + 1.0) / 2.0) * 100.0

        composite = (
            weights["cash"] * cash_metrics["multi_horizon_cash_score"]
            + weights["val_flow"] * company.valuation_flow_score
            + weights["guidance"] * adjusted_guidance
            + weights["news"] * normalized_news
        )

        return {
            "nse_symbol": company.nse_symbol,
            "company_name": company.company_name,
            "cap_tier": company.cap_tier,
            "eligible": True,
            "composite_score": round(composite, 2),
            "pillar_scores": {
                "1_multi_horizon_cash": cash_metrics["multi_horizon_cash_score"],
                "2_valuation_and_flow": round(company.valuation_flow_score, 2),
                "3_forward_drishti": round(adjusted_guidance, 2),
                "4_news_and_policy": round(normalized_news, 2),
            },
            **cash_metrics,
        }
