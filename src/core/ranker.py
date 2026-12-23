
from src.core.cash_engine import ArthaDrishtiCashEngine, CompanyAnalysisInput


class SegregatedCapRanker:
    def __init__(self):
        self.engine = ArthaDrishtiCashEngine()

    def generate_top_10_by_tier(self, companies: list[CompanyAnalysisInput]) -> dict[str, list[dict]]:
        leaderboards = {"LARGE_CAP": [], "MID_CAP": [], "SMALL_CAP": []}

        for comp in companies:
            result = self.engine.evaluate_company(comp)
            if result["eligible"] and comp.cap_tier in leaderboards:
                leaderboards[comp.cap_tier].append(result)

        for tier, items in leaderboards.items():
            items.sort(key=lambda x: x["composite_score"], reverse=True)
            top_items = items[:10]
            for idx, item in enumerate(top_items, start=1):
                item["rank"] = idx
            leaderboards[tier] = top_items

        return leaderboards
