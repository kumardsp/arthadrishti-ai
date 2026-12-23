cd ~/projects/arthadrishti-ai

cat << 'EOF' > docs/HANDOFF.md
# ArthaDrishti-AI — Project Architecture & Engineering Handoff Summary

## 1. Project Identity & Hardware Architecture
- **Project Name:** **ArthaDrishti-AI** (`~/projects/arthadrishti-ai`) — *Artha* (capital allocation & balance-sheet economics) + *Drishti* (forward-looking vision) + local GPU *AI*.
- **Target Positioning:** Open-source GitHub showcase engineered for **CEOs, CTOs, and institutional engineering leaders**.
- **Local Workstation Specs:** Ubuntu desktop, **64 GB RAM**, **Ryzen 7**, **NVIDIA GeForce RTX 3060 (12 GB VRAM)**, Driver `590.44.01` (`CUDA 13.1`), running PyTorch (`cu126`).
- **Operational Control Rules:**
  - `/home/pd` retains `chattr +a` (append-only protection); all active project files live cleanly inside `~/projects/arthadrishti-ai`.
  - **Manual-Start Only:** Docker (`restart: "no"`), PostgreSQL (`./dbdata`), and Ollama (`systemctl disable ollama`) stay off at boot and are started/stopped manually (`make db-up` / `make db-down`).

---

## 2. Core Financial Fundamentals & Custom Methodology (`docs/FINANCIAL_METHODOLOGY.md`)
1. **Pure Bank Cash First (`CFO` & `FCF`):**
   - Core health is measured strictly via **Cash Flow from Operations (`CFO`)** (actual rupees hitting the bank account) and **Free Cash Flow (`FCF = CFO - CapEx`)**. Unpaid customer bills (`Trade Receivables`) receive zero credit until collected.
2. **Annual Cash Vintage Aging (Cohort Decay):**
   - Tracks each year's uncollected profit gap ($\max(0, \text{PAT}_t - \text{CFO}_t)$) as an independent vintage cohort, curing older gaps first (FIFO) when future `CFO > PAT`, and decaying recovery probability over time:
     - **Age 0 (< 1 year):** 70% recovery probability
     - **Age 1 (1–2 years):** 30% recovery probability
     - **Age 2+ (> 2 years):** 0% recovery probability (treated as permanent cash leakage)
3. **Multi-Horizon Cycle Evaluation (`5Y / 10Y / 15Y / 20Y`):**
   - Evaluates `CFO` CAGR, positive cash consistency, and **Cash-ROCE** (`CFO / (Equity + Debt)`) across 5-, 10-, 15-, and 20-year horizons (recency-weighted `40% / 30% / 20% / 10%`).
4. **Forensic Governance & Solvency Gatekeepers (Pre-Ranking Disqualifiers):**
   - **Promoter Pledge Ceiling:** `Promoter Pledged Shares <= 5.0%`
   - **Cash Interest Coverage:** `CFO / Interest Paid >= 4.0x` (non-financial firms)
   - **Debt-to-Equity Ceiling:** `Total Debt / Shareholder Equity <= 0.80` (non-financial firms)
   - **Auditor Integrity:** Zero statutory auditor resignations.
5. **Forward *Drishti* Signals (4 Con-Call & Presentation Metrics):**
   - Extracts **Order Book Visibility**, **Capacity Utilization (75–85% sweet spot)**, **CapEx Commercialization Date (`COD`)**, and **Margin Outlook**, discounted by a historical **Say-vs-Do** management credibility multiplier.

---

## 3. Segregated SEBI Market-Cap Ranking Hierarchy

| Rank | Scoring Pillar | Large Cap (Ranks 1–100) | Mid Cap (Ranks 101–250) | Small Cap (Ranks 251+) |
| :---: | :--- | :---: | :---: | :---: |
| **1** | **Multi-Horizon Bank Cash (`5Y/10Y/15Y/20Y` + Vintage)** | **45%** | **50%** | **55%** |
| **2** | **Valuation (`P/FCF`) & Institutional Flow** | **25%** | **25%** | **25%** |
| **3** | **Forward Guidance (*Drishti* — Qwen-2.5-14B)** | **20%** | **15%** | **15%** |
| **4** | **News & Policy Catalysts (FinBERT Time-Decayed)** | **10%** | **10%** | **5%** |

---

## 4. Codebase & Infrastructure Inventory (`~/projects/arthadrishti-ai`)

| Layer | Files Built | Status & Verification |
| :--- | :--- | :--- |
| **1. Environment & Build** | `.venv` (PyTorch `cu126`), `requirements.txt`, `Makefile`, `.gitignore`, `.env` | PyTorch `cuda` active on **RTX 3060 (12,288 MiB VRAM)**; `make db-up`, `make db-down`, `make test`, `make run-ui` configured. |
| **2. Database (`Docker`)** | `docker/docker-compose.yml`, `db/schema.sql`, `./dbdata` | **PostgreSQL 16 + TimescaleDB + `pgvector`** running manually with 7 tables (`companies`, `daily_prices`, `annual_financials`, `cash_vintage_cohorts`, `forward_guidance`, `news_macro_events`, `top_10_rankings`). |
| **3. Deterministic Core** | `docs/FINANCIAL_METHODOLOGY.md`, `src/core/db.py`, `src/core/cash_engine.py`, `src/core/ranker.py`, `tests/test_cash_engine.py` | `make test` passed 4/4 unit tests (`100%`). |
| **4. Data Ingestion** | `src/ingestion/universe_and_financials.py`, `src/ingestion/deep_history_loader.py` | Seeded 22 Indian companies across `LARGE_CAP`, `MID_CAP`, and `SMALL_CAP`; ingested `CFO`, `CapEx`, `FCF`, and `PAT` (`USD -> INR` normalized). |
| **5. Local RTX 3060 AI** | `src/intelligence/finbert_scorer.py`, `src/ingestion/news_crawler.py`, `src/intelligence/drishti_pdf_parser.py` | **PyTorch FP16 `ProsusAI/finbert` + `BAAI/bge-small-en-v1.5`** on CUDA + **Ollama `qwen2.5:14b`** BSE con-call PDF extractor. |
| **6. Ranking & Terminal** | `src/pipelines/run_ranking.py`, `ui/dashboard.py` | Saves daily Top 10 snapshots per cap tier; **Streamlit Executive Terminal** (`http://localhost:8501`). |

---

## 5. Daily Operational Commands
```bash
# Start session
sudo systemctl start docker          # Only needed once after Ubuntu reboot
cd ~/projects/arthadrishti-ai && source .venv/bin/activate
make db-up                           # Start PostgreSQL container

# Run pipelines & UI
make test                            # Run pytest suite
python3 -m src.ingestion.news_crawler
python3 -m src.pipelines.run_ranking
make run-ui                          # Launch Executive Terminal at http://localhost:8501

# End session cleanly
make db-down                         # Stop PostgreSQL container
