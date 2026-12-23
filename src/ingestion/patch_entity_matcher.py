
with open("src/ingestion/news_crawler.py", "r") as f:
    code = f.read()

old_func = """def match_symbols(text_blob: str, alias_map: dict) -> list:
    lower_blob = text_blob.lower()
    return [sym for sym, terms in alias_map.items() if any(t in lower_blob for t in terms)]"""

new_func = """import re

def match_symbols(text_blob: str, alias_map: dict) -> list:
    matched = []
    for sym, terms in alias_map.items():
        for term in terms:
            # Short 2-3 letter tickers (BEL, LT, ITC) require exact uppercase word-boundary match
            if len(term) <= 3:
                if re.search(r"\\b" + re.escape(term.upper()) + r"\\b", text_blob):
                    matched.append(sym)
                    break
            else:
                if re.search(r"\\b" + re.escape(term) + r"\\b", text_blob, flags=re.IGNORECASE):
                    matched.append(sym)
                    break
    return matched"""

assert old_func in code
with open("src/ingestion/news_crawler.py", "w") as f:
    f.write(code.replace(old_func, new_func, 1))
print("Upgraded entity linker to strict word-boundary matching!")
