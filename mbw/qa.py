"""問答 Agent：模型自己決定要用哪個工具（讀目錄、讀頁面、搜尋新聞卡、看某天早報），
看夠了才回答，而且每個事實都要附 [[新聞卡]] 與日期。知識庫沒有的就說沒有。"""
import json
import re

from .config import ROOT, SITE_URL
from .pages import LINK_RE, parse, sections
from . import wiki

QA_SYS = """你是「財經早報 Wiki」的問答助理。你只能根據工具查到的知識庫內容回答，不能用你自己的記憶。

可以用的工具：
- list_pages(kind)：列出頁面目錄。kind 是 topic（總經主題）、company（公司）或 brief（每日早報）
- read_page(slug)：讀一個頁面的全文（主題頁有「最新狀態」和「時間軸」）
- search_news(query)：用關鍵字搜尋新聞卡，回傳最相關的 8 則（日期、標題、重點）
- get_brief(date)：讀某一天的早報，date 格式 YYYY-MM-DD

這些「工具」由程式代你執行：請不要使用模型內建的 function calling／tool calls，只用純文字輸出 JSON。
每一步只輸出一個 JSON：
- 要用工具：{"thought": "為什麼要查這個", "action": "工具名稱", "args": {...}}
- 可以回答了：{"thought": "...", "answer": "繁體中文回答", "citations": ["新聞卡slug", ...]}

回答規則：
1. 先查再答，通常先 list_pages 或 search_news，再 read_page。
2. 每個事實後面標 [[新聞卡slug]]，並寫出日期；citations 列出用到的 slug。
3. 知識庫查不到的，直接說「知識庫目前沒有這方面的資料」，不要猜。
4. 不預測行情、不給買賣建議；被問到時說明你只整理已發生的新聞，再提供知識庫裡相關的事實。
5. 新聞卡是「預期」或「看法」時，回答也要寫成預期或某人的看法。
今天的日期：{today}；知識庫收錄 {first} 到 {last} 的新聞。"""


class KB:
    def __init__(self):
        self.reload()

    def reload(self):
        self.pages = {p["slug"]: p for p in wiki.all_pages()}
        self.news = [p for p in self.pages.values() if p["type"] == "news"]
        self._vec = None

    def _index(self):
        from sklearn.feature_extraction.text import TfidfVectorizer
        docs = [f"{p['meta'].get('title', '')} {p['meta'].get('summary', '')} {p['body']}" for p in self.news]
        self._tf = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 3), sublinear_tf=True)
        self._vec = self._tf.fit_transform(docs) if docs else None

    def list_pages(self, kind="topic"):
        out = []
        for p in self.pages.values():
            if p["type"] == kind:
                m = p["meta"]
                out.append({"slug": p["slug"], "title": m.get("title"), "updated": m.get("updated", m.get("date")),
                            "news_count": m.get("news_count"), "summary": m.get("summary", "")[:60]})
        return sorted(out, key=lambda x: str(x.get("slug")), reverse=(kind == "brief"))[:40]

    def read_page(self, slug):
        p = self.pages.get(slug) or self.pages.get(f"brief-{slug}")
        if not p:
            return {"error": f"找不到頁面 {slug}"}
        body = p["body"]
        if p["type"] in ("topic", "company"):
            secs = sections(body)
            tl = secs.get("時間軸", "").splitlines()[:25]
            body = f"## 最新狀態\n{secs.get('最新狀態', '')}\n\n## 時間軸（最新 25 則）\n" + "\n".join(tl)
        return {"slug": p["slug"], "title": p["meta"].get("title"), "type": p["type"], "content": body[:1300]}

    def search_news(self, query, k=8):
        if not self.news:
            return []
        if self._vec is None:
            self._index()
        from sklearn.metrics.pairwise import cosine_similarity
        sims = cosine_similarity(self._tf.transform([query]), self._vec)[0]
        best = sims.argsort()[::-1][:k]
        return [{"slug": self.news[i]["slug"], "date": self.news[i]["meta"].get("date"),
                 "title": self.news[i]["meta"].get("title"), "summary": self.news[i]["meta"].get("summary", ""),
                 "status": self.news[i]["meta"].get("status"), "score": round(float(sims[i]), 3)}
                for i in best if sims[i] > 0.02]

    def get_brief(self, date):
        return self.read_page(f"brief-{date}")


def ask(llm, kb, question, history=None, max_steps=6):
    """回傳 (回答, 引用, 執行軌跡)。"""
    import datetime as dt
    dates = sorted(p["meta"].get("date", "") for p in kb.news)
    sys = QA_SYS.replace("{today}", dt.date.today().isoformat()).replace(
        "{first}", dates[0] if dates else "-").replace("{last}", dates[-1] if dates else "-")
    convo = ""
    for q, a in (history or [])[-3:]:
        convo += f"使用者之前問：{q}\n你之前答：{a[:300]}\n"
    head = convo + f"使用者的問題：{question}"
    steps_txt = []          # 每一步的（摘要, 完整結果）

    def prompt():
        # 輸入保持精簡：較早的步驟只留摘要，最近 2 步才放完整結果（各最多 1,400 字）
        parts = [head]
        for i, (summ, full) in enumerate(steps_txt):
            parts.append(full if i >= len(steps_txt) - 2 else summ)
        return "\n\n".join(parts)

    trace = []
    tools = {"list_pages": kb.list_pages, "read_page": kb.read_page,
             "search_news": kb.search_news, "get_brief": kb.get_brief}
    for step in range(max_steps):
        out = llm.chat(sys, prompt(), task="qa")
        if isinstance(out, list):      # 模型偶爾把 JSON 包成 list
            out = next((x for x in out if isinstance(x, dict)), {})
        if "answer" in out:
            cites = [c for c in out.get("citations", []) if c in kb.pages]
            cites += [l for l in re.findall(r"\[\[([^\]|]+)", out["answer"]) if l in kb.pages and l not in cites]
            trace.append({"step": step + 1, "thought": out.get("thought", ""), "action": "answer"})
            return out["answer"], cites, trace
        name, args = out.get("action"), out.get("args") or {}
        if name not in tools:
            result = {"error": f"沒有 {name} 這個工具"}
        else:
            try:
                result = tools[name](**args)
            except TypeError as e:
                result = {"error": f"參數錯誤：{e}"}
        trace.append({"step": step + 1, "thought": out.get("thought", ""), "action": name, "args": args,
                      "result": (f"{len(result)} 筆" if isinstance(result, list) else
                                 result.get("title") or result.get("error", "") if isinstance(result, dict) else "")})
        call = f"[第 {step + 1} 步] 你呼叫了 {name}({json.dumps(args, ensure_ascii=False)})"
        full = call + "，結果：\n" + json.dumps(result, ensure_ascii=False)[:1400]
        summ = call + f"（結果已讀過：{trace[-1]['result']}）"
        steps_txt.append((summ, full))
    head += ""
    out = llm.chat(sys, prompt() + "\n\n已經查了很多步，請根據目前查到的內容直接回答（JSON 格式，含 answer 與 citations）。", task="qa")
    if isinstance(out, list):
        out = next((x for x in out if isinstance(x, dict)), {})
    return out.get("answer", "抱歉，這題我沒能整理出答案。"), out.get("citations", []), trace


def linkify(text, kb):
    def rep(m):
        slug, label = m.group(1).strip(), m.group(2)
        p = kb.pages.get(slug)
        if not p:
            return label or slug
        title = label or (p["meta"].get("date", "") + " " + p["meta"].get("title", slug)).strip()
        return f"[{title}]({SITE_URL}#/p/{slug})"
    return LINK_RE.sub(rep, text)


def build_app(llm):
    import gradio as gr
    kb = KB()

    def respond(question, history):
        hist = [(h["content"], history[i + 1]["content"]) for i, h in enumerate(history[:-1])
                if h.get("role") == "user" and history[i + 1].get("role") == "assistant"] if history and isinstance(history[0], dict) else []
        answer, cites, trace = ask(llm, kb, question, hist)
        steps = "\n".join(
            f"{t['step']}. **{t['action']}** {json.dumps(t.get('args', {}), ensure_ascii=False) if t.get('args') else ''}"
            f" → {t.get('result', '')}  \n   _{t.get('thought', '')}_" for t in trace)
        refs = "\n".join(f"- {kb.pages[c]['meta'].get('date', '')} [{kb.pages[c]['meta'].get('title', c)}]({SITE_URL}#/p/{c})"
                         for c in cites if c in kb.pages)
        return (linkify(answer, kb) + (f"\n\n**引用的新聞卡**\n{refs}" if refs else "")
                + f"\n\n<details><summary>Agent 查了什麼（{len(trace)} 步）</summary>\n\n{steps}\n</details>")

    examples = ["過去兩週 Fed 官員對降息的說法有什麼變化？", "最近有哪些新聞可能影響台積電？",
                "這段期間油價為什麼大漲或大跌？", "12 月以來美國通膨數據怎麼樣？", "明天台股會漲嗎？",
                "知識庫裡有比特幣的新聞嗎？"]
    kw_ci = dict(examples=examples, title="📰 財經早報 Wiki 問答",
                 description=f"只根據知識庫裡的每日新聞回答，每個事實附新聞卡與日期。不預測行情、不提供投資建議。｜網站：{SITE_URL}")
    try:
        demo = gr.ChatInterface(respond, type="messages", **kw_ci)
    except TypeError:                     # 新版 Gradio 預設就是 messages 格式
        demo = gr.ChatInterface(respond, **kw_ci)
    demo.respond = respond
    return demo


def launch(llm, share=True, **kw):
    return build_app(llm).launch(share=share, **kw)
