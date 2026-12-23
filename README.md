# ArthaDrishti-AI
### Self-Hosted Institutional Equity Intelligence & Forward-Guidance Engine for Indian Markets (NSE/BSE)

**ArthaDrishti-AI** (*Artha* = capital allocation & balance-sheet economics + *Drishti* = forward-looking foresight) is an open-source, local-first quantitative research platform built for Indian listed equities. Rather than ranking stocks on rearview accounting profits (`PAT`) or noisy headlines, it enforces a strict **Pure Bank Cash First** hierarchy, tracks **Annual Cash Vintage Aging**, filters out governance traps, and uses local GPU inference (**PyTorch FP16 FinBERT + Qwen-2.5-14B**) to extract forward projections from corporate filings.

---

## Key Architectural Differentiators

1. **Pure Bank Cash First (`CFO` & `FCF`):** Evaluates core business health strictly using verified cash entering the company's bank account (`Cash Flow from Operations`) and surplus cash after capital expenditures (`Free Cash Flow = CFO - CapEx`). Unpaid invoices (`Trade Receivables`) receive **zero credit** until collected.
2. **Annual Cash Vintage Aging (FIFO Cohort Decay):** Tracks each fiscal year's uncollected cash gap (\(\max(0, \text{PAT}_t - \text{CFO}_t)\)) as an independent vintage cohort, curing older gaps first when subsequent `CFO > PAT`, and decaying recovery probability over time (`70%` at Age 0 → `30%` at Age 1 → `0%` after 2+ years).
3. **Multi-Horizon Cycle Testing (`5Y / 10Y / 15Y / 20Y`):** Benchmarks `CFO` compounding, cash consistency, and `Cash-ROCE` across rolling 5-, 10-, 15-, and 20-year windows (`40% / 30% / 20% / 10%` recency weighting).
4. **SEBI Market-Cap Segregation:** Independent data pipelines, forensic gatekeepers, and ranking weights for **Large Caps (Ranks 1–100)**, **Mid Caps (Ranks 101–250)**, and **Small Caps (Ranks 251+)**.
5. **100% Local GPU Sovereignty (Zero Cloud Lock-In):** Runs PyTorch FP16 sentiment scoring and quantized 14B LLM PDF reasoning locally on a single consumer GPU (**NVIDIA RTX 3060 12GB VRAM**).

---

## System Architecture

```text
+-----------------------------------------------------------------------------------+
|                        PRIMARY-SOURCE INDIAN DATA LAYER                           |
|  NSE/BSE Master Universe  |  12-20Yr Cash Flows & BS  |  ET / Mint / BS / PIB RSS  |
+-------------+------------------------+---------------------------+----------------+
              |                        |                           |
              v                        v                           v
+---------------------------+  +-----------------------+  +-------------------------+
| Deterministic Cash Engine |  | Local RTX 3060 (12GB) |  | Local RTX 3060 (12GB)   |
| - Pure Bank Cash (CFO/FCF)|  | PyTorch FP16 FinBERT  |  | Ollama Qwen-2.5-14B     |
| - Annual Vintage Aging    |  | + BGE-Small (384d)    |  | Con-Call PDF Extractor  |
| - Governance Gatekeepers  |  | (~620 MB VRAM)        |  | (~9.0 GB VRAM, Batch)   |
+-------------+-------------+  +-----------+-----------+  +------------+------------+
              |                            |                           |
              +----------------------------+---------------------------+
                                           |
                                           v
              +---------------------------------------------------------+
              |      PostgreSQL 16 + TimescaleDB + pgvector (Docker)    |
              |  companies | annual_financials | cash_vintage_cohorts   |
              |  forward_guidance | news_macro_events | top_10_rankings |
              +----------------------------+----------------------------+
                                           |
                                           v
              +---------------------------------------------------------+
              |       Segregated Top 10 Ranker & Executive Terminal     |
              |   Large Cap Top 10  |  Mid Cap Top 10  |  Small Cap 10  |
              |           Streamlit + Plotly UI (localhost:8501)        |
              +---------------------------------------------------------+

```

## Quickstart & Daily Operations Runbook

### 1. Start Local Infrastructure (Manual-Boot Safe)
```bash
sudo systemctl start docker
cd ~/projects/arthadrishti-ai
source .venv/bin/activate
make db-up
```

### 2. Refresh Data & Generate Top 10 Leaderboards
```bash
# 1. Nifty 500 market-cap tiering & Pure Bank Cash financials
python3 -m src.ingestion.nifty500_loader

# 2. Deep 12+ year financial history & Annual Cash Vintage cohorts
python3 -m src.ingestion.deep_history_loader

# 3. Indian financial news & policy sentiment (RTX 3060 FinBERT + BGE-Small)
python3 -m src.ingestion.news_crawler

# 4. Optional: Forward guidance extraction from con-call PDFs (RTX 3060 Qwen-2.5-14B)
sudo snap start ollama
python3 -m src.intelligence.drishti_pdf_parser
sudo snap stop ollama

# 5. Compute segregated Large, Mid & Small Cap Top 10 leaderboards
python3 -m src.pipelines.run_ranking
```

### 3. Launch Executive Terminal UI
```bash
make run-ui   # Opens at http://localhost:8501 (Ctrl+C to stop)
```

### 4. Clean Shutdown (Release All RAM & GPU VRAM)
```bash
# One-command full shutdown (stops TimescaleDB, Ollama, and Docker):
make shutdown

# Or stop individual services manually:
make db-down
sudo snap stop ollama
sudo systemctl stop docker
```
