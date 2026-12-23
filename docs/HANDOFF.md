# ArthaDrishti-AI — Complete Engineering & Financial Handoff Summary
*Last Updated: December 22, 2026 (Evening IST) | Location: Bengaluru, India*

---

## 1. Project Identity & Workstation Configuration
- **Repository Location:** `~/projects/arthadrishti-ai` (Git branch: `main`, all local files committed, **MIT Licensed**).
- **Positioning:** Self-hosted, institutional-grade quantitative equity intelligence & forward-guidance engine for Indian markets (**NSE / BSE**), designed as an open-source GitHub showcase for **CEOs, CTOs, and engineering leaders**.
- **Workstation Specs:** Ubuntu desktop | **64 GB RAM** | **AMD Ryzen 7** | **NVIDIA GeForce RTX 3060 (12 GB VRAM)** | Driver `590.44.01` (`CUDA 13.1`) | PyTorch (`cu126`).
- **System Safety & Manual-Start Rules:**
  - `/home/pd` has `chattr +a` (append-only protection); all active project code and `./dbdata` reside inside `~/projects/arthadrishti-ai`.
  - **Manual Start Only (No Auto-Boot):** Docker (`systemctl disable docker`, `restart: "no"`), PostgreSQL (`make db-up` / `make db-down`), and Ollama (`snap disable ollama`, `sudo snap start/stop ollama`) remain off at boot until started manually.

---

## 2. Core Financial Methodology (`docs/FINANCIAL_METHODOLOGY.md`)
1. **Pure Bank Cash First (`CFO` & `FCF`):** Evaluates core business health strictly using verified cash entering the bank account (`Cash Flow from Operations`) and surplus cash after capital expenditures (`Free Cash Flow = CFO - CapEx`). Unpaid invoices (`Trade Receivables`) receive **zero credit** until collected.
2. **Annual Cash Vintage Aging (FIFO Cohort Decay):** Tracks each year's uncollected cash gap ($\max(0, \text{PAT}_t - \text{CFO}_t)$) as an independent vintage cohort, curing older gaps first when future `CFO > PAT`, and decaying recovery probability over time:
   - **Age 0 (< 1 year):** 70% recovery probability
   - **Age 1 (1–2 years):** 30% recovery probability
   - **Age 2+ (> 2 years):** 0% recovery probability (treated as permanent cash leakage)
3. **Multi-Horizon Cycle Evaluation (`5Y / 10Y / 15Y / 20Y`):** Benchmarks `CFO` CAGR, positive cash consistency, and `Cash-ROCE` (`CFO / (Equity + Debt)`) across 5-, 10-, 15-, and 20-year horizons (recency-weighted `40% / 30% / 20% / 10%`).
4. **Forensic Governance & Solvency Gatekeepers (Hard Disqualifiers):**
   - `Promoter Pledged Shares <= 5.0%`
   - `Cash Interest Coverage (CFO / Interest Paid) >= 4.0x` (non-financial firms)
   - `Debt-to-Equity <= 0.80` (non-financial firms)
   - Zero statutory auditor resignations in trailing 12 months
5. **Segregated SEBI Market-Cap Scoring Weights:**

| Rank | Scoring Pillar | Large Cap (1–100) | Mid Cap (101–250) | Small Cap (251+) |
| :---: | :--- | :---: | :---: | :---: |
| **1** | **Multi-Horizon Bank Cash (`5Y/10Y/15Y/20Y` + Vintage)** | **45%** | **50%** | **55%** |
| **2** | **Valuation (`P/FCF`) & Institutional Flow** | **25%** | **25%** | **25%** |
| **3** | **Forward Guidance (*Drishti* — Qwen-2.5-14B)** | **20%** | **15%** | **15%** |
| **4** | **News & Policy Catalysts (FinBERT Time-Decayed)** | **10%** | **10%** | **5%** |

---

## 3. Complete Codebase Inventory (All Built & Verified)
- **Docs & Repo Config:** `README.md`, `LICENSE` (MIT), `docs/FINANCIAL_METHODOLOGY.md`, `docs/HANDOFF.md`, `.github/workflows/ci.yml` (`ruff` + `pytest`), `Makefile`, `requirements.txt`, `.gitignore`, `.env`.
- **Database:** `docker/docker-compose.yml` (`timescale/timescaledb-ha:pg16`), `db/schema.sql` (7 tables: `companies`, `daily_prices`, `annual_financials`, `cash_vintage_cohorts`, `forward_guidance`, `news_macro_events`, `top_10_rankings`), local data in `./dbdata`.
- **Core Engine & Tests:** `src/core/db.py`, `src/core/cash_engine.py`, `src/core/ranker.py`, `tests/test_cash_engine.py` (`4/4` tests passing).
- **Data Ingestion:** `src/ingestion/universe_and_financials.py` (22 starter stocks + `USD -> INR` normalization), `src/ingestion/deep_history_loader.py` (12+ yr Screener archive + vintage cohort persistence), `src/ingestion/nifty500_loader.py` (resumable Nifty 500 cap-tier classifier & batch loader).
- **Local RTX 3060 AI:** `src/intelligence/finbert_scorer.py` (`ProsusAI/finbert` FP16 + `BAAI/bge-small-en-v1.5`), `src/ingestion/news_crawler.py` (word-boundary entity matcher), `src/intelligence/drishti_pdf_parser.py` (`PyMuPDF` + Ollama `qwen2.5:14b` PDF guidance extractor).
- **Ranking & UI:** `src/pipelines/run_ranking.py`, `ui/dashboard.py` (Streamlit + Plotly Executive Terminal at `http://localhost:8501`).

---

## 4. Pending Action Items for Tomorrow (December 23, 2026)

### Priority 1: Push Repository to GitHub
1. Create a new empty repository named **`arthadrishti-ai`** on GitHub (`https://github.com` — leave README and `.gitignore` unchecked).
2. Run from `~/projects/arthadrishti-ai`:
   ```bash
   cd ~/projects/arthadrishti-ai
   GITHUB_USER="<your-github-username>"
   git remote add origin "https://github.com{GITHUB_USER}/arthadrishti-ai.git"
   git push -u origin main
3. Verify the GitHub Actions CI workflow (ArthaDrishti-AI CI) turns green on the repository's Actions tab.

Priority 2: Scale Data & Run Full Nifty 500 Leaderboards

bash
sudo systemctl start docker
cd ~/projects/arthadrishti-ai && source .venv/bin/activate
make db-up
python3 -m src.ingestion.nifty500_loader     # Resumable batch ingestion across 500 NSE stocks
python3 -m src.ingestion.news_crawler        # Refresh Indian financial newspaper & PIB sentiment
python3 -m src.pipelines.run_ranking         # Generate Large, Mid, and Small Cap Top 10 lists
make run-ui                                  # Inspect at http://localhost:8501
Use code with caution.
