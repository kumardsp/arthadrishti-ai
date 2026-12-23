import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import torch
from sqlalchemy import text

from src.core.cash_engine import ArthaDrishtiCashEngine
from src.core.db import engine
from src.pipelines.run_ranking import fetch_company_inputs_from_db

st.set_page_config(
    page_title="ArthaDrishti-AI | Institutional Indian Equity Terminal",
    page_icon="📊",
    layout="wide",
)

# Custom dark institutional styling
st.markdown("""
<style>
    .main-header { font-size: 2.1rem; font-weight: 700; margin-bottom: 0.2rem; }
    .sub-header { color: #9ca3af; font-size: 1.0rem; margin-bottom: 1.5rem; }
    .metric-card { background-color: #111827; padding: 1rem; border-radius: 0.5rem; border: 1px solid #1f2937; }
</style>
""", unsafe_allow_html=True)

st.markdown('<div class="main-header">ArthaDrishti-AI — Financial Foresight Terminal</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="sub-header">Self-Hosted Institutional Equity Research Engine for Indian Markets (NSE/BSE) • '
    'Pure Bank Cash First • Annual Cash Vintage Aging • Local RTX 3060 AI</div>',
    unsafe_allow_html=True,
)

# --- Top System Status Row ---
gpu_status = f"CUDA Active ({torch.cuda.get_device_name(0)})" if torch.cuda.is_available() else "CPU Mode"
with engine.connect() as conn:
    total_companies = conn.execute(text("SELECT COUNT(*) FROM companies")).scalar() or 0
    total_news = conn.execute(text("SELECT COUNT(*) FROM news_macro_events")).scalar() or 0
    latest_run = conn.execute(text("SELECT MAX(run_date) FROM top_10_rankings")).scalar()

c1, c2, c3, c4 = st.columns(4)
c1.metric("SEBI Universe Tracked", f"{total_companies} NSE Companies")
c2.metric("Local AI Compute", gpu_status)
c3.metric("Scored News / Macro Items", f"{total_news:,}")
c4.metric("Latest Leaderboard Snapshot", str(latest_run or "Pending Run"))

st.divider()

# --- Section 1: Segregated Top 10 Leaderboards ---
st.subheader("Segregated Top 10 Research Leaderboards (By SEBI Market-Cap Tier)")

tier_tabs = st.tabs([
    "Large Cap Top 10 (Ranks 1–100 | 45/25/20/10)",
    "Mid Cap Top 10 (Ranks 101–250 | 50/25/15/10)",
    "Small Cap Top 10 (Ranks 251+ | 55/25/15/5)",
])

tier_keys = ["LARGE_CAP", "MID_CAP", "SMALL_CAP"]

for tab, tier_key in zip(tier_tabs, tier_keys):
    with tab:
        query = text("""
            SELECT r.rank AS "Rank",
                   r.nse_symbol AS "NSE Symbol",
                   c.company_name AS "Company Name",
                   c.sector AS "Sector",
                   r.composite_score AS "ArthaDrishti Score",
                   r.multi_horizon_cash_score AS "Bank Cash (5-20Y)",
                   r.vintage_health_score AS "Vintage Health %",
                   r.valuation_flow_score AS "Valuation & Flow",
                   r.forward_drishti_score AS "Forward Drishti",
                   r.news_catalyst_score AS "News Catalyst"
            FROM top_10_rankings r
            JOIN companies c ON r.nse_symbol = c.nse_symbol
            WHERE r.cap_tier = :tier
              AND r.run_date = (SELECT MAX(run_date) FROM top_10_rankings WHERE cap_tier = :tier)
            ORDER BY r.rank ASC
        """)
        df_top = pd.read_sql(query, engine, params={"tier": tier_key})
        if df_top.empty:
            st.info(f"No ranked companies found for {tier_key}. Run `make rank` first.")
        else:
            st.dataframe(df_top, use_container_width=True, hide_index=True)

st.divider()

# --- Section 2: Company Fundamental & Pure Bank Cash Deep-Dive ---
st.subheader("Company Deep-Dive: Pure Bank Cash (CFO) vs. Accounting Profit (PAT)")

with engine.connect() as conn:
    sym_rows = conn.execute(
        text("SELECT nse_symbol, company_name, cap_tier FROM companies ORDER BY cap_tier, nse_symbol")
    ).fetchall()

symbol_labels = {f"{r[0]} — {r[1]} [{r[2]}]": r[0] for r in sym_rows}
if not symbol_labels:
    st.warning("No companies found in database yet. Run `make ingest-universe` first.")
    st.stop()

selected_label = st.selectbox("Select an NSE Listed Company to Audit:", list(symbol_labels.keys()))
selected_sym = symbol_labels[selected_label]

fin_df = pd.read_sql(
    text("""
        SELECT fiscal_year, revenue, pat, cfo, capex, fcf, total_debt, shareholder_equity, interest_paid
        FROM annual_financials
        WHERE nse_symbol = :sym
        ORDER BY fiscal_year ASC
    """),
    engine,
    params={"sym": selected_sym},
)

left_col, right_col = st.columns([2, 1])

with left_col:
    if not fin_df.empty:
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=fin_df["fiscal_year"].astype(str),
            y=fin_df["cfo"],
            name="Actual Bank Cash (CFO)",
            marker_color="#10b981",
        ))
        fig.add_trace(go.Bar(
            x=fin_df["fiscal_year"].astype(str),
            y=fin_df["fcf"],
            name="Free Cash Flow (FCF = CFO - CapEx)",
            marker_color="#3b82f6",
        ))
        fig.add_trace(go.Scatter(
            x=fin_df["fiscal_year"].astype(str),
            y=fin_df["pat"],
            name="Accounting Profit (PAT)",
            mode="lines+markers",
            line={"color": "#f59e0b", "width": 3},
        ))
        fig.update_layout(
            title=f"{selected_sym} — Multi-Year Pure Bank Cash vs. Paper Profit (INR Crores)",
            barmode="group",
            template="plotly_dark",
            xaxis_title="Fiscal Year",
            yaxis_title="INR Crores",
            legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "right", "x": 1},
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.warning("No annual financial history loaded for this company yet.")

with right_col:
    st.markdown("#### Annual Cash Vintage Audit")
    vintage_df = pd.read_sql(
        text("""
            SELECT origin_fiscal_year AS "Origin FY",
                   initial_gap AS "Initial Gap (Cr)",
                   remaining_uncollected AS "Uncollected (Cr)",
                   cohort_age_years AS "Age (Yrs)",
                   recovery_probability AS "Recovery Prob"
            FROM cash_vintage_cohorts
            WHERE nse_symbol = :sym
            ORDER BY origin_fiscal_year DESC
        """),
        engine,
        params={"sym": selected_sym},
    )
    if vintage_df.empty:
        st.success("Zero uncollected cash gaps across all evaluated years (100% Cash Realization).")
    else:
        st.dataframe(vintage_df, use_container_width=True, hide_index=True)

    st.markdown("#### Latest FinBERT News & Catalysts")
    news_df = pd.read_sql(
        text("""
            SELECT published_at::date AS "Date",
                   event_tier AS "Tier",
                   sentiment_score AS "Sentiment",
                   headline AS "Headline"
            FROM news_macro_events
            WHERE :sym = ANY(matched_symbols)
            ORDER BY published_at DESC
            LIMIT 5
        """),
        engine,
        params={"sym": selected_sym},
    )
    if news_df.empty:
        st.caption("No matched financial news headlines in the trailing window.")
    else:
        st.dataframe(news_df, use_container_width=True, hide_index=True)

st.divider()


# --- Section 3: Forensic Gatekeeper Audit Log ---
@st.cache_data(ttl=300, show_spinner="Running Forensic Gatekeeper Audit across universe...")
def get_disqualified_companies() -> pd.DataFrame:
    all_inputs = fetch_company_inputs_from_db()
    cash_eng = ArthaDrishtiCashEngine()
    disqualified = []
    for c_in in all_inputs:
        res = cash_eng.evaluate_company(c_in)
        if not res["eligible"]:
            disqualified.append({
                "NSE Symbol": res["nse_symbol"],
                "Company": res["company_name"],
                "Cap Tier": res["cap_tier"],
                "Disqualification Reasons": " | ".join(res["disqualification_reasons"]),
            })
    return pd.DataFrame(disqualified)


with st.expander("Forensic Gatekeeper Audit Log (Disqualified / High-Risk Companies)"):
    df_disq = get_disqualified_companies()
    if not df_disq.empty:
        st.dataframe(df_disq, use_container_width=True, hide_index=True)
    else:
        st.success("All evaluated companies passed Promoter Pledge, Debt-to-Equity, and Cash Interest Coverage gatekeepers.")

st.caption(
    "Disclaimer: ArthaDrishti-AI provides deterministic quantitative research rankings for analytical and educational purposes only. "
    "This software does not constitute SEBI-registered investment advice."
)

