import datetime
import json
import logging
import os
import re
import time

import pymupdf
import requests
from sentence_transformers import SentenceTransformer
from sqlalchemy import text

from src.core.db import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

BSE_CODE_MAP = {
    "TCS": "532540", "INFY": "500209", "HINDUNILVR": "500696", "ITC": "500875",
    "LT": "500510", "TITAN": "500114", "SUNPHARMA": "524715", "BEL": "500049",
    "PIDILITIND": "500331", "HDFCBANK": "500180", "POLYCAB": "542652",
    "CUMMINSIND": "500480", "ASTRAL": "532830", "PERSISTENT": "533179",
    "DIXON": "540699", "KPITTECH": "542651", "SUPREMEIND": "509930",
    "FINEORG": "541557", "CERA": "532443", "RATNAMANI": "520111",
    "KPRMILL": "532889", "DEEPAKNTR": "506401",
}

def create_bse_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://bseindia.com",
        "Origin": "https://bseindia.com",
    })
    try:
        session.get("https://bseindia.com", timeout=10)
    except requests.RequestException as exc:
        logger.debug(f"BSE session warmup skipped: {exc}")
    return session

def sync_bse_codes():
    with engine.begin() as conn:
        for sym, bse_code in BSE_CODE_MAP.items():
            conn.execute(
                text("UPDATE companies SET bse_code = :bse WHERE nse_symbol = :sym"),
                {"bse": bse_code, "sym": sym},
            )


def _normalize_company_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    for suffix in (" limited", " ltd", " india", " industries", " corporation", " corp"):
        cleaned = cleaned.replace(suffix, "")
    return " ".join(cleaned.split())


def sync_all_bse_codes_from_master(session: requests.Session | None = None) -> int:
    """
    Automatically populates `bse_code` (and `isin` if missing) for all companies in PostgreSQL
    using BSE's official active equity master endpoint, with Screener fallback for stragglers.
    """
    sync_bse_codes()  # Seed known core mappings first
    sess = session or create_bse_session()

    with engine.connect() as conn:
        unmapped = conn.execute(
            text("SELECT nse_symbol, company_name, isin FROM companies WHERE bse_code IS NULL")
        ).fetchall()

    if not unmapped:
        logger.info("All registered companies already have BSE scrip codes mapped.")
        return 0

    bse_api = "https://api." + "bseindia.com"
    params = {"Group": "", "Scripcode": "", "industry": "", "segment": "Equity", "status": "Active"}

    by_isin: dict[str, str] = {}
    by_id: dict[str, str] = {}
    by_name: dict[str, tuple[str, str | None]] = {}

    try:
        resp = sess.get(bse_api, params=params, timeout=20)
        if resp.status_code == 200 and "json" in resp.headers.get("Content-Type", "").lower():
            for row in resp.json():
                code = str(row.get("SCRIP_CD", "")).strip()
                if not code.isdigit():
                    continue
                isin_val = str(row.get("ISIN_NUMBER", "")).strip().upper()
                scrip_id = str(row.get("scrip_id", "")).strip().upper()
                full_name = str(row.get("Scrip_Name", "")).strip()
                if isin_val:
                    by_isin[isin_val] = code
                if scrip_id:
                    by_id[scrip_id] = code
                if full_name:
                    by_name[_normalize_company_name(full_name)] = (code, isin_val or None)
            logger.info(f"Loaded {len(by_id)} active equity scrips from BSE Master API.")
    except (requests.RequestException, ValueError) as exc:
        logger.warning(f"BSE Master API lookup warning ({exc}); falling back to Screener header scan.")

    matched_updates: list[dict[str, str | None]] = []
    still_missing: list[str] = []

    for sym, cname, isin in unmapped:
        sym_u = sym.strip().upper()
        isin_u = (isin or "").strip().upper()
        found_code = None
        found_isin = isin_u or None

        if isin_u and isin_u in by_isin:
            found_code = by_isin[isin_u]
        elif sym_u in by_id:
            found_code = by_id[sym_u]
        else:
            norm = _normalize_company_name(cname)
            if norm in by_name:
                found_code, master_isin = by_name[norm]
                found_isin = found_isin or master_isin

        if found_code:
            matched_updates.append({"sym": sym, "bse": found_code, "isin": found_isin})
        else:
            still_missing.append(sym)

    # Secondary fallback: check Screener company page header for any remaining unmapped symbols
    for sym in still_missing:
        try:
            scr_url = "/".join(["https://www." + "screener.in", "company", sym, ""])
            r = requests.get(scr_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
            if r.status_code == 200:
                m = re.search(r"BSE:\s*(\d{6})", r.text)
                if m:
                    matched_updates.append({"sym": sym, "bse": m.group(1), "isin": None})
            time.sleep(0.4)
        except requests.RequestException:
            continue

    if matched_updates:
        with engine.begin() as conn:
            for item in matched_updates:
                conn.execute(
                    text("""
                        UPDATE companies
                        SET bse_code = :bse,
                            isin = COALESCE(isin, :isin),
                            updated_at = NOW()
                        WHERE nse_symbol = :sym
                          AND NOT EXISTS (
                              SELECT 1 FROM companies c2
                              WHERE c2.bse_code = :bse AND c2.nse_symbol <> :sym
                          )
                    """),
                    item,
                )

    logger.info(f"Mapped {len(matched_updates)}/{len(unmapped)} additional Nifty 500 companies to BSE scrip codes.")
    return len(matched_updates)


def fetch_latest_bse_guidance_pdf(session: requests.Session, bse_code: str, days_back: int = 120) -> dict | None:
    api_url = "https://api." + "bseindia.com"
    end_dt = datetime.date.today()
    start_dt = end_dt - datetime.timedelta(days=days_back)

    params = {
        "pageno": 1,
        "strCat": "-1",
        "strPrevDate": start_dt.strftime("%Y%m%d"),
        "strScrip": bse_code,
        "strSearch": "P",
        "strToDate": end_dt.strftime("%Y%m%d"),
        "strType": "C",
        "subcategory": "-1",
    }

    try:
        resp = session.get(api_url, params=params, timeout=15)
        if resp.status_code != 200 or "json" not in resp.headers.get("Content-Type", "").lower():
            return None
        rows = resp.json().get("Table", [])
    except (requests.RequestException, ValueError):
        return None

    for item in rows:
        subj = item.get("NEWSSUB", "")
        subcat = item.get("SUBCATNAME", "")
        att = item.get("ATTACHMENTNAME", "")
        combined = f"{subj} {subcat}".lower()

        if att and any(k in combined for k in ["transcript", "investor presentation", "earnings call", "analyst meet"]):
            source_type = "CONCALL_TRANSCRIPT" if "transcript" in combined else "INVESTOR_PPT"
            pdf_url = "https://www." + f"bseindia.com{att}"
            return {
                "filing_date": item.get("NEWS_DT", str(end_dt))[:10],
                "source_type": source_type,
                "subject": subj,
                "pdf_url": pdf_url,
            }
    return None

def extract_pdf_text(pdf_path: str, max_pages: int = 25) -> str:
    doc = pymupdf.open(pdf_path)
    chunks = []
    for page_num in range(min(len(doc), max_pages)):
        chunks.append(f"--- PAGE {page_num + 1} ---\n{doc[page_num].get_text('text')}")
    doc.close()
    return "\n".join(chunks)[:18000]

def extract_drishti_with_qwen(nse_symbol: str, company_name: str, pdf_text: str) -> dict:
    ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    prompt = f"""
You are an institutional Indian equity research analyst. Extract ONLY concrete, forward-looking business projections for {company_name} ({nse_symbol}) from the following filing text. Ignore marketing fluff.

FILING TEXT:
{pdf_text}

Return a strict JSON object with these exact keys:
{{
  "order_book_status": "1-sentence summary of order book size/growth or 'Not disclosed'",
  "capacity_utilization_pct": <float between 0 and 100, or null if not mentioned>,
  "capex_timeline_summary": "1-sentence summary of planned CapEx amount and commercial start quarter",
  "margin_outlook": "EXPANDING" | "STABLE" | "COMPRESSING",
  "guidance_score": <float from 0 to 100 based on concrete order visibility, healthy 75-85% utilization, and funded CapEx>
}}
"""
    resp = requests.post(
        f"{ollama_host}/api/generate",
        json={
            "model": "qwen2.5:14b",
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.1, "num_ctx": 8192},
        },
        timeout=180,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["response"])

def run_drishti_extraction(limit_companies: int = 5):
    session = create_bse_session()
    sync_all_bse_codes_from_master(session=session)
    embedder = SentenceTransformer("BAAI/bge-small-en-v1.5", device="cpu")
    os.makedirs("data/raw_pdfs", exist_ok=True)

    with engine.connect() as conn:
        targets = conn.execute(text("""
            SELECT nse_symbol, company_name, bse_code
            FROM companies
            WHERE bse_code IS NOT NULL
            ORDER BY mcap_rank ASC
            LIMIT :lim
        """), {"lim": limit_companies}).fetchall()

    insert_sql = text("""
        INSERT INTO forward_guidance (
            nse_symbol, filing_date, source_type, order_book_status,
            capacity_utilization_pct, capex_timeline_summary, margin_outlook,
            guidance_score, pdf_url, embedding
        )
        VALUES (
            :sym, :fdate, :stype, :ob,
            :util, :capex, :margin,
            :gscore, :url, CAST(:emb AS vector)
        );
    """)

    for sym, cname, bse_code in targets:
        try:
            logger.info(f"[{sym}] Checking BSE filings (Scrip {bse_code}) & local PDFs...")
            filing = fetch_latest_bse_guidance_pdf(session, bse_code)
            local_fallback = f"data/raw_pdfs/{sym}_TRANSCRIPT.pdf"

            if filing:
                pdf_file = f"data/raw_pdfs/{sym}_{filing['source_type']}.pdf"
                pdf_resp = session.get(filing["pdf_url"], timeout=30)
                pdf_resp.raise_for_status()
                with open(pdf_file, "wb") as f:
                    f.write(pdf_resp.content)
                fdate, stype, url = filing["filing_date"], filing["source_type"], filing["pdf_url"]
            elif os.path.exists(local_fallback):
                pdf_file = local_fallback
                fdate, stype, url = str(datetime.date.today()), "CONCALL_TRANSCRIPT", "LOCAL_PDF"
            else:
                logger.info(f"[{sym}] BSE API returned non-JSON/no PDF; place {local_fallback} to parse locally.")
                continue

            pdf_text = extract_pdf_text(pdf_file)
            logger.info(f"[{sym}] Running Qwen-2.5-14B on RTX 3060...")
            extracted = extract_drishti_with_qwen(sym, cname, pdf_text)

            summary_blob = f"{extracted.get('order_book_status', '')} {extracted.get('capex_timeline_summary', '')}"
            emb = embedder.encode(summary_blob, normalize_embeddings=True).tolist()
            emb_str = "[" + ",".join(f"{x:.6f}" for x in emb) + "]"

            with engine.begin() as conn:
                conn.execute(insert_sql, {
                    "sym": sym,
                    "fdate": fdate,
                    "stype": stype,
                    "ob": extracted.get("order_book_status", "Not disclosed"),
                    "util": extracted.get("capacity_utilization_pct"),
                    "capex": extracted.get("capex_timeline_summary", "Not disclosed"),
                    "margin": extracted.get("margin_outlook", "STABLE"),
                    "gscore": float(extracted.get("guidance_score", 65.0)),
                    "url": url,
                    "emb": emb_str,
                })
            logger.info(f"[{sym}] Saved Qwen-2.5-14B Drishti score ({extracted.get('guidance_score')}) to PostgreSQL!")
        except (requests.RequestException, ValueError, RuntimeError, OSError) as exc:
            logger.error(f"[{sym}] Drishti PDF extraction failed: {exc}")

if __name__ == "__main__":
    run_drishti_extraction(limit_companies=5)
