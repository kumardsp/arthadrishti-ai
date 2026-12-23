# ArthaDrishti-AI: Financial Methodology & Quantitative Architecture

## 1. Core Philosophy: Pure Bank Cash First
ArthaDrishti-AI evaluates Indian listed companies (NSE/BSE) strictly using verified bank cash movements rather than accrual accounting profits:
1. **Primary Truth (`CFO` & `FCF`):** Core health is measured via Cash Flow from Operations (`CFO`) and Free Cash Flow (`FCF = CFO - CapEx`). Unpaid customer invoices (`Receivables`) receive zero credit until collected.
2. **Annual Cash Vintage Aging:** Each fiscal year's uncollected cash gap ($\max(0, \text{PAT}_t - \text{CFO}_t)$) is tracked as an independent vintage cohort:
   - Age 0 (< 1 year): **70% recovery probability**
   - Age 1 (1–2 years): **30% recovery probability**
   - Age 2+ (> 2 years): **0% recovery probability** (permanent cash leakage)
3. **Multi-Horizon Cycle Testing (`5Y / 10Y / 15Y / 20Y`):** Evaluates cash durability across 5-, 10-, 15-, and 20-year horizons (recency-weighted `40% / 30% / 20% / 10%`).

## 2. Forensic Governance & Solvency Gatekeepers
- **Promoter Pledge Ceiling:** `Promoter Pledged Shares <= 5.0%`
- **Cash Interest Coverage:** `CFO / Interest Paid >= 4.0x` (non-financial firms)
- **Debt-to-Equity Ceiling:** `Total Debt / Shareholder Equity <= 0.80` (non-financial firms)
- **Auditor Integrity:** Zero statutory auditor resignations in the trailing 12 months.

## 3. Segregated Cap-Tier Scoring Weights (SEBI / AMFI Universe)
| Pillar | Large Cap (1–100) | Mid Cap (101–250) | Small Cap (251+) |
| :--- | :---: | :---: | :---: |
| **1. Multi-Horizon Bank Cash (`5Y/10Y/15Y/20Y`)** | **45%** | **50%** | **55%** |
| **2. Valuation & Institutional Flow** | **25%** | **25%** | **25%** |
| **3. Forward Guidance (*Drishti*)** | **20%** | **15%** | **15%** |
| **4. News & Policy Catalysts** | **10%** | **10%** | **5%** |
