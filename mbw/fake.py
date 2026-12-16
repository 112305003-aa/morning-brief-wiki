"""離線測試用：假新聞＋假模型。讓整個流程在沒有 API key、不連網時也能跑，用來檢查程式本身。"""
import datetime as dt
import hashlib
import json
import random
import re

HEADLINES = [
    ("Fed's Powell signals patience on further rate cuts", "Reuters", "en"),
    ("US CPI rises 0.3% in November, core inflation steady", "CNBC", "en"),
    ("Nonfarm payrolls beat expectations as unemployment holds at 4.2%", "Bloomberg", "en"),
    ("Oil prices jump as OPEC+ extends output cuts", "Reuters", "en"),
    ("Nvidia shares slip on export control worries", "MarketWatch", "en"),
    ("10-year Treasury yield climbs to two-week high", "CNBC", "en"),
    ("Wall Street closes higher led by tech stocks", "AP", "en"),
    ("US weighs new tariffs on imported chips", "WSJ", "en"),
    ("台積電 11 月營收年增 3 成 創同期新高", "經濟日報", "zh"),
    ("外資賣超台股 200 億元 加權指數下跌", "工商時報", "zh"),
    ("央行理監事會前夕 市場預期利率按兵不動", "中央社", "zh"),
    ("新台幣兌美元收盤升值 2 角", "鉅亨網", "zh"),
    ("費半指數大漲 帶動台股電子權值股", "自由時報", "zh"),
    ("分析師：AI 伺服器需求明年仍強勁", "數位時代", "zh"),
    ("中國 11 月出口年增率放緩", "聯合新聞網", "zh"),
    ("中東衝突升溫 國際油價震盪", "中央社", "zh"),
]

TOPIC_KW = [("fed-rates", r"Fed|Powell|rate cut|聯準會|降息"), ("us-inflation", r"CPI|inflation|通膨"),
            ("us-jobs", r"payrolls|unemployment|就業"), ("oil-energy", r"Oil|OPEC|油價"),
            ("semiconductors-ai", r"Nvidia|chip|台積電|AI|費半"), ("treasury-yields", r"Treasury|殖利率"),
            ("us-stocks", r"Wall Street|費半"), ("tariffs-trade", r"tariff|關稅"),
            ("taiwan-stocks", r"台股|外資|加權"), ("tw-central-bank", r"央行|新台幣"),
            ("china-economy", r"中國"), ("geopolitics", r"中東|衝突")]


def fake_collect(day, log=print, **kw):
    rnd = random.Random(day.toordinal())
    picks = rnd.sample(HEADLINES, 13)
    out = []
    for t, src, lang in picks:
        h = hashlib.md5(f"{day}{t}".encode()).hexdigest()[:6]
        out.append({"id": "n" + h, "title": t, "source": src, "url": f"https://example.com/{h}",
                    "published": day.isoformat(), "lang": lang, "query": "fake"})
    return out


def _payload(user):
    try:
        return json.loads(user)
    except Exception:
        m = re.search(r"\{.*\}|\[.*\]", user, re.S)
        try:
            return json.loads(m.group(0)) if m else {}
        except Exception:
            return {}


class FakeLLM:
    def __init__(self):
        self.calls = []
        self.model = "fake"

    def chat(self, system, user, task="chat", **kw):
        self.calls.append({"task": task, "model": "fake:model", "seconds": 0, "prompt_tokens": len(user) // 2,
                           "completion_tokens": 200})
        p = _payload(user)
        return getattr(self, "_" + task)(p, user)

    def _rank(self, p, user):
        top = []
        for c in p[:10]:
            t = c["標題"]
            topics = [k for k, rx in TOPIC_KW if re.search(rx, t)][:2] or ["us-stocks"]
            comps = []
            if re.search("台積電", t):
                comps.append({"slug": "tsmc", "name": "台積電"})
            if re.search("Nvidia", t):
                comps.append({"slug": "nvidia", "name": "NVIDIA"})
            h = int(hashlib.md5(t.encode()).hexdigest(), 16)
            slug = "-".join(re.findall(r"[a-z]+", t.lower())[:4]) or f"tw-news-{h % 1000}"
            top.append({"id": c["id"], "title_zh": t, "summary": f"{t}。", "why": "可能影響市場對利率與企業獲利的看法。",
                        "status": "expectation" if re.search("預期|signals|weighs|分析師", t) else "fact",
                        "topics": topics, "companies": comps, "slug": slug,
                        "econ": h % 4 + 2, "equity": (h // 7) % 4 + 2})
        return {"top": top, "merged": []}

    def _plan(self, p, user):
        steps = {}
        for c in p["今日新聞卡"]:
            for t in c["建議主題"][:2]:
                steps.setdefault(f"topics/{t}", []).append(c)
            for co in c["公司"]:
                steps.setdefault(f"companies/{co}", []).append(c)
        return {"steps": [{"page": pg, "action": "update", "reason": "今日有相關新聞",
                           "timeline": [{"news": c["slug"], "text": c["標題"]} for c in cs]} for pg, cs in steps.items()],
                "skipped": []}

    def _state(self, p, user):
        out = []
        for job in p:
            cards = job["今天的新聞卡"]
            s = "".join(f"{c['標題']}{'（市場預期）' if c['status'] == 'expectation' else ''}。[[{c['slug']}]]" for c in cards[:2])
            out.append({"page": job["page"], "state": s.replace("。[[", "[[").replace("]]", "]]。")})
        return {"pages": out}

    _round = 0

    def _review(self, p, user):
        FakeLLM._round += 1
        e = p["準備寫入"][0]
        if FakeLLM._round % 2 == 1:   # 單數輪故意退回一次，測試修改流程
            return {"verdict": "fail", "issues": [{"page": e["page"], "where": "state", "news": e["timeline"][0]["news"],
                                                   "sentence": e["state"][:30], "problem": "(c) 預期寫得像已發生",
                                                   "fix": "加上「市場預期」"}]}
        return {"verdict": "pass", "issues": []}

    def _revise(self, p, user):
        return {"pages": [{"page": e["page"], "state": e["state"], "timeline": e["timeline"]} for e in p["原稿"]]}

    def _qa(self, p, user):
        if "search_news" not in user:
            q = user.split("使用者的問題：")[-1][:20]
            return {"thought": "先搜尋相關新聞卡", "action": "search_news", "args": {"query": q}}
        slugs = re.findall(r'"slug": "([a-z0-9-]+)"', user)[:2]
        return {"thought": "已找到相關新聞", "answer": "根據知識庫：" + "；".join(f"[[{s}]]" for s in slugs),
                "citations": slugs}
