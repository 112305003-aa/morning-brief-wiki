"""收集新聞：用 Google News RSS 的日期搜尋抓「某一天」的新聞，所以也能回補過去的日子。"""
import datetime as dt
import difflib
import hashlib
import re
from urllib.parse import quote

from .config import EDITIONS, PER_QUERY, QUERIES


def gnews_url(query, lang, day):
    nxt = day + dt.timedelta(days=1)
    q = f"{query} after:{day:%Y-%m-%d} before:{nxt:%Y-%m-%d}"
    return f"https://news.google.com/rss/search?q={quote(q)}&{EDITIONS[lang]}"


def _norm(title):
    return re.sub(r"[\W_]+", "", title.lower())


def _clean_title(title, source):
    if source and title.endswith(" - " + source):
        return title[: -len(source) - 3].strip()
    return re.sub(r"\s+-\s+[^-]{2,40}$", "", title).strip()


def collect(day, queries=QUERIES, per_query=PER_QUERY, log=print):
    import feedparser
    items, seen = [], set()
    for lang, q in queries:
        url = gnews_url(q, lang, day)
        try:
            feed = feedparser.parse(url)
        except Exception as e:  # 單一來源失敗不影響其他來源
            log(f"   ⚠️ {q} 抓取失敗：{e}")
            continue
        n = 0
        for e in feed.entries:
            if n >= per_query:
                break
            src = (e.get("source") or {}).get("title", "") if isinstance(e.get("source"), dict) else ""
            title = _clean_title(e.get("title", ""), src)
            pub = e.get("published_parsed")
            pub_day = dt.date(pub.tm_year, pub.tm_mon, pub.tm_mday) if pub else day
            if abs((pub_day - day).days) > 1:        # 日期搜尋偶爾混入別天，排除
                continue
            key = _norm(title)
            if not key or key in seen:
                continue
            seen.add(key)
            items.append({
                "id": "n" + hashlib.md5(key.encode()).hexdigest()[:6],
                "title": title, "source": src or "未知媒體", "url": e.get("link", ""),
                "published": pub_day.isoformat(), "lang": lang, "query": q,
            })
            n += 1
    return dedupe(items)


def dedupe(items, threshold=0.82):
    """標題幾乎一樣的（不同媒體轉載同一則）只留第一則。"""
    out = []
    for it in items:
        k = _norm(it["title"])
        if any(difflib.SequenceMatcher(None, k, _norm(o["title"])).ratio() > threshold for o in out if o["lang"] == it["lang"]):
            continue
        out.append(it)
    return out
