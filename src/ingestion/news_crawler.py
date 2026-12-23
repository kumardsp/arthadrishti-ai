import hashlib
import logging
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlunparse

import feedparser
import trafilatura
from sqlalchemy import text

from src.core.db import engine
from src.intelligence.finbert_scorer import LocalFinBERTScorer

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Build structured RSS URLs via urlunparse (scheme, netloc, path, params, query, fragment)

INDIAN_FEEDS = [
    ("ET",   urlunparse(("https", "economictimes." + "indiatimes.com", "/markets/stocks/rssfeeds/2146842.cms", "", "", ""))),
    ("MINT", urlunparse(("https", "www.livemint." + "com", "/rss/markets", "", "", ""))),
    ("BS",   urlunparse(("https", "www.business-standard." + "com", "/rss/markets-106.rss", "", "", ""))),
    ("MC",   urlunparse(("https", "www.moneycontrol." + "com", "/rss/marketreports.xml", "", "", ""))),
    ("PIB",  urlunparse(("https", "pib.gov." + "in", "/RssMain.aspx", "", "ModId=6&Lang=1&Regid=3", ""))),
    ("RBI",  urlunparse(("https", "www.rbi.org." + "in", "/pressreleases_rss.xml", "", "", ""))),
]

def load_company_patterns() -> dict[str, list[re.Pattern]]:
    """Pre-compiles word-boundary regex patterns for every NSE symbol and company alias."""
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT nse_symbol, company_name, aliases FROM companies")).fetchall()

    compiled_map: dict[str, list[re.Pattern]] = {}
    for sym, name, aliases in rows:
        terms = {sym.lower(), name.lower()}
        if aliases:
            terms.update(a.lower() for a in aliases if len(a) >= 2)

        patterns = []
        for term in terms:
            # Short 2-3 letter tickers (BEL, LT, ITC) require exact uppercase word-boundary match
            if len(term) <= 3:
                patterns.append(re.compile(r"\b" + re.escape(term.upper()) + r"\b"))
            else:
                patterns.append(re.compile(r"\b" + re.escape(term) + r"\b", flags=re.IGNORECASE))
        compiled_map[sym] = patterns

    return compiled_map


def match_symbols(text_blob: str, pattern_map: dict[str, list[re.Pattern]]) -> list[str]:
    matched = []
    for sym, patterns in pattern_map.items():
        if any(pat.search(text_blob) for pat in patterns):
            matched.append(sym)
    return matched


def extract_full_article(url: str) -> str:
    try:
        downloaded = trafilatura.fetch_url(url)
        if downloaded:
            extracted = trafilatura.extract(downloaded, include_comments=False, include_tables=False)
            if extracted:
                return extracted[:4000]
    except (ValueError, RuntimeError, OSError) as exc:
        logger.debug(f'Article extraction skipped: {exc}')
    return ""


def _chunk_list(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def crawl_and_score_indian_news(fetch_full_text_for_matches: bool = False, batch_size: int = 5):
    pattern_map = load_company_patterns()
    scorer = LocalFinBERTScorer()
    raw_items = []
    seen_hashes = set()

    # Format: (source_label, feed_url, max_entries)
    feeds_to_poll = [(src, url, 15) for src, url in INDIAN_FEEDS]

    # Targeted batched Indian financial news search for all 300 registered NSE companies
    with engine.connect() as conn:
        comp_rows = conn.execute(
            text("SELECT nse_symbol, company_name FROM companies ORDER BY mcap_rank ASC")
        ).fetchall()

    for batch in _chunk_list(comp_rows, batch_size):
        or_clauses = " OR ".join(f'"{sym}"' for sym, _ in batch)
        q = quote_plus(f"({or_clauses}) stock India")
        gnews_url = urlunparse(("https", "news." + "google.com", "/rss/search", "", f"q={q}&hl=en-IN&gl=IN&ceid=IN:en", ""))
        feeds_to_poll.append(("INDIA_NEWS", gnews_url, 25))

    logger.info(f"Polling {len(feeds_to_poll)} RSS feeds across {len(comp_rows)} NSE companies...")

    for idx, (source, feed_url, max_entries) in enumerate(feeds_to_poll, start=1):
        try:
            feed = feedparser.parse(feed_url)
        except (ValueError, RuntimeError, OSError) as exc:
            logger.warning(f"Skipping feed {source}: {exc}")
            continue

        for entry in feed.entries[:max_entries]:
            headline = entry.get("title", "").strip()
            summary = entry.get("summary", "").strip()
            link = entry.get("link", headline)
            if not headline:
                continue

            url_hash = hashlib.sha256(link.encode("utf-8")).hexdigest()
            if url_hash in seen_hashes:
                continue
            seen_hashes.add(url_hash)

            try:
                pub_dt = parsedate_to_datetime(entry.published) if entry.get("published") else datetime.now(UTC)
            except (ValueError, TypeError):
                pub_dt = datetime.now(UTC)
                
            matched = match_symbols(f"{headline} {summary}", pattern_map)
            if not matched and source not in ("PIB", "RBI"):
                continue
            full_text = ""
            if matched and fetch_full_text_for_matches and link.startswith("http"):
                full_text = extract_full_article(link)

            raw_items.append({
                "published_at": pub_dt,
                "source": source,
                "headline": headline,
                "summary": summary,
                "full_text": full_text or summary,
                "url_hash": url_hash,
                "matched_symbols": matched,
            })

        # Polite delay between batched Google News RSS requests
        if source == "INDIA_NEWS" and idx % 10 == 0:
            time.sleep(0.5)

    if not raw_items:
        logger.warning("No news items retrieved from RSS feeds.")
        return

    logger.info(f"Running PyTorch FinBERT + BGE-Small inference on {len(raw_items)} articles (Device: {scorer.device})...")
    scored_items = scorer.score_and_embed(raw_items)

    insert_sql = text("""
        INSERT INTO news_macro_events (
            published_at, source, event_tier, matched_symbols,
            headline, full_text, url_hash, sentiment_score, embedding
        )
        VALUES (
            :pub, :src, :tier, :syms,
            :head, :body, :hash, :sent, CAST(:emb AS vector)
        )
        ON CONFLICT (url_hash) DO NOTHING;
    """)

    inserted = 0
    with engine.begin() as conn:
        for item in scored_items:
            emb_str = "[" + ",".join(f"{x:.6f}" for x in item["embedding"]) + "]"
            res = conn.execute(insert_sql, {
                "pub": item["published_at"],
                "src": item["source"],
                "tier": item["event_tier"],
                "syms": item["matched_symbols"],
                "head": item["headline"],
                "body": item["full_text"],
                "hash": item["url_hash"],
                "sent": item["sentiment_score"],
                "emb": emb_str,
            })
            inserted += res.rowcount

    logger.info(f"Completed! Scored {len(scored_items)} articles on {scorer.device}; inserted {inserted} new rows into PostgreSQL.")


if __name__ == "__main__":
    crawl_and_score_indian_news()

