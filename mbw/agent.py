"""每日 Agent：收集 → 排序 → 規劃 → 寫入 → 審查（Reflection）→ lint → 發布。

每一步的輸入輸出都存在 runs/<早報日期>/，工具呼叫記在 trace.jsonl，方便展示與除錯。
早報日期 D 整理的是 D 前一天（news_day）的新聞。
"""
import datetime as dt
import json
import re
import time

from . import wiki
from .collect import collect
from .config import COMPANY_ALIASES, ROOT, TOP_N, TOPICS
from .pages import dump, is_slug, links, parse, sections, join_sections


# ---------------------------------------------------------------- AGENTS.md 規則
def rules(name):
    """從 AGENTS.md 讀出某一節，直接放進提示詞：規則只寫一份，Agent 一定照著做。"""
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(rf"^## [^\n]*{re.escape(name)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else ""


# ---------------------------------------------------------------- 工具（Tool Use）
class Tools:
    """Agent 能用的工具。每次呼叫都記錄參數與結果摘要。"""

    def __init__(self, trace_path, log=print, fetch=None):
        self.trace_path = trace_path
        self.events = []
        self.log = log
        self.fetch = fetch or collect

    def call(self, name, **args):
        t0 = time.time()
        result = getattr(self, "_" + name)(**args)
        if isinstance(result, (list, dict)):
            brief = f"{len(result)} 筆"
        elif name == "read_page":
            brief = f"{len(result)} 字" if result else "（新頁面）"
        else:
            brief = str(result).replace("\n", " ")[:60]
        ev = {"time": dt.datetime.now().strftime("%H:%M:%S"), "tool": name,
              "args": {k: (str(v)[:60]) for k, v in args.items()}, "result": brief,
              "seconds": round(time.time() - t0, 2)}
        self.events.append(ev)
        with open(self.trace_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return result

    def _fetch_news(self, day):
        return self.fetch(day, log=self.log)

    def _list_pages(self):
        out = []
        for folder in ["wiki/topics", "wiki/companies"]:
            for p in sorted((ROOT / folder).glob("*.md")):
                meta, body = parse(p.read_text(encoding="utf-8"))
                state = sections(body).get("最新狀態", "").strip()
                out.append({"page": f"{folder.split('/')[1]}/{p.stem}", "title": meta.get("title"),
                            "state": re.sub(r"\[\[[^\]]+\]\]", "", state)[:80]})
        return out

    def _read_page(self, page):
        p = ROOT / "wiki" / f"{page}.md"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def _write_file(self, path, text):
        p = ROOT / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return f"寫入 {path}（{len(text)} 字）"

    def _run_lint(self, only_files=None):
        return wiki.lint(only_files)


# ---------------------------------------------------------------- 提示詞
RANK_SYS = """你是「台美財經早報」的編輯。輸入是一天的候選新聞（只有標題與媒體，沒有內文）。
請完成：
1. 把報導同一件事的新聞合併，只留一則代表。
2. 依下面的評分標準，替每個事件打兩個分數：econ（對總體經濟的影響 0–5）、equity（對台股／美股的影響 0–5）。
3. 選出 econ+equity 最高的 {n} 則。
4. 對選出的每一則寫出欄位（全部用繁體中文，slug 用英文）：
   - id：候選新聞的 id（必須是輸入裡有的）
   - title_zh：改寫成清楚的繁中標題
   - summary：一句話重點，只能根據標題，不可以補上標題沒有的數字、原因或結果
   - why：為什麼重要（對經濟或股市的可能影響，一句話，要寫成「可能」）
   - status：fact（已經發生的事）／expectation（預期、預測、可能）／opinion（評論、分析師看法）
   - topics：從這個清單選 1–3 個：{topics}
   - companies：明確提到的上市公司，[{{"slug": "英文小寫連字號", "name": "中文或常用名"}}]，沒有就 []
   - slug：3–6 個英文單字的小寫連字號摘要，例如 fed-holds-rates-steady
   - econ、equity：整數分數

評分標準（摘自 AGENTS.md）：
{rubric}

只輸出 JSON：{{"top": [...], "merged": [["保留的id", "被合併的id", ...], ...]}}"""

PLAN_SYS = """你是知識庫的規劃員。根據今天的新聞卡和現有頁面，先產出「今日 ingest 計畫」，之後才逐項執行。
規則：
- 每則新聞至少寫進一個頁面（主題頁 topics/<slug> 或公司頁 companies/<slug>）；真的無關就放進 skipped 並寫原因。
- 主題頁只能用現有的 topics/*；公司頁可以新建，action 寫 create，並給 name。
- 每個頁面的每則新聞寫一行時間軸：一句話、有主詞和動作、只寫新聞卡上有的事實；status 是 expectation 的要寫成「預期／可能」，opinion 要寫出是誰的看法。
- 時間軸不要寫日期和引用，系統會自動加。
只輸出 JSON：
{"steps": [{"page": "topics/fed-rates", "action": "update", "name": "", "reason": "為什麼要更新",
            "timeline": [{"news": "新聞卡slug", "text": "時間軸內容"}]}],
 "skipped": [{"news": "slug", "reason": "..."}]}"""

STATE_SYS = """你負責改寫每個頁面的「最新狀態」。輸入：頁面目前的最新狀態、最近的時間軸、今天新增的新聞卡。
規則（摘自 AGENTS.md）：
{rules}
輸出：每頁 2–4 句繁體中文，每一句結尾都要有 [[新聞卡slug]] 引用（可以引用舊時間軸裡的 slug）。
只輸出 JSON：{{"pages": [{{"page": "topics/fed-rates", "state": "..."}}]}}"""

REVIEW_SYS = """你是嚴格的事實審查員。你只看得到今天的新聞卡（標題、重點、status），以及 Agent 準備寫進知識庫的句子。
逐句檢查：
(a) 句子有沒有 [[slug]] 引用，而且引用的新聞卡確實支持這句話
(b) 有沒有超出新聞卡的內容（多出來的數字、原因、結果）
(c) status 是 expectation 的新聞，有沒有被寫成已經發生
(d) status 是 opinion 的新聞，有沒有被寫成事實
只回報真正的問題，不要挑措辭。
只輸出 JSON：{"verdict": "pass" 或 "fail",
 "issues": [{"page": "...", "where": "state" 或 "timeline", "news": "相關slug", "sentence": "有問題的句子", "problem": "哪一條、為什麼", "fix": "建議改法"}]}"""

REVISE_SYS = """你依審查意見修改句子。只改有問題的地方，其他保持原樣，規則同前（每句要有 [[slug]]，預期要寫成預期）。
只輸出 JSON：{"pages": [{"page": "...", "state": "修改後的最新狀態（沒改就原樣）",
 "timeline": [{"news": "slug", "text": "修改後的時間軸內容（沒改就原樣）"}]}]}"""


def company_slug(x):
    x = str(x or "").strip().lower()
    return COMPANY_ALIASES.get(x, x)


def safe_text(t):
    """給執行紀錄用：把模型文字裡的 [[...]]（包含被截斷的）改成「...」，避免變成壞連結。"""
    t = re.sub(r"\[\[([^\]]*)\]\]", r"「\1」", str(t or ""))
    return t.replace("[[", "「").replace("]]", "」").replace("|", "／").replace("\n", " ")


def _j(obj):
    return json.dumps(obj, ensure_ascii=False)


def items(out, key):
    """模型有時回 {"key": [...]}、有時直接回 [...]，也可能包一層別的名字；一律整理成 dict 的 list。"""
    if isinstance(out, list):
        val = out
    elif isinstance(out, dict):
        val = out.get(key)
        if val is None:      # 例如回成 {"result": [...]}：取裝最多 dict 的那個 list 欄位
            lists = [v for v in out.values() if isinstance(v, list)]
            val = max(lists, key=lambda v: sum(isinstance(x, dict) for x in v)) if lists else []
            if not val and all(k in out for k in ("page",)):
                val = [out]
        if isinstance(val, dict):
            val = [val]
    else:
        val = []
    return [x for x in (val or []) if isinstance(x, dict)]


# ---------------------------------------------------------------- 各階段
def stage_rank(llm, cands):
    topics = ", ".join(TOPICS)
    sys = RANK_SYS.format(n=TOP_N, topics=topics, rubric=rules("影響評分標準"))
    # 用 1、2、3… 的短編號給模型，比 n3f2a1b 這種亂碼不容易抄錯
    num = {str(i): c["id"] for i, c in enumerate(cands, 1)}
    slim = [{"id": i, "媒體": c["source"], "標題": c["title"]} for i, c in enumerate(cands, 1)]
    ids = {c["id"]: c for c in cands}
    by_low = {c["id"].lower(): c["id"] for c in cands}
    by_title = {c["title"].strip(): c["id"] for c in cands}

    def match(it):
        for k in ("id", "ID", "候選id", "news_id"):
            v = str(it.get(k, "")).strip().lstrip("#")
            if v in num:
                return num[v]
            if v in ids:
                return v
            if v.lower() in by_low:
                return by_low[v.lower()]
        for k in ("標題", "title", "original_title"):
            v = str(it.get(k, "")).strip()
            if v in by_title:
                return by_title[v]
        return None

    top, used = [], set()
    for attempt in range(2):
        out = llm.chat(sys, _j(slim) if attempt == 0 else
                       _j(slim) + "\n\n注意：上一次輸出的 id 都對不上。每一則的 id 必須是上面列表中的數字編號（1 到 "
                       + str(len(cands)) + "），並放在 top 陣列裡。", task="rank")
        cand_items = items(out, "top")
        for it in cand_items:
            mid = match(it)
            if mid and mid not in used:
                it["id"] = mid
                used.add(mid)
                top.append(it)
        if top:
            break
    checked = []
    for it in top:
        it["econ"] = max(0, min(5, int(it.get("econ", 0) or 0)))
        it["equity"] = max(0, min(5, int(it.get("equity", 0) or 0)))
        it["score"] = it["econ"] + it["equity"]
        it["topics"] = [t for t in it.get("topics", []) if t in TOPICS][:3] or ["us-stocks"]
        comps, seen_c = [], set()
        for c in it.get("companies") or []:
            if isinstance(c, dict):
                sl = company_slug(c.get("slug"))
                if is_slug(sl) and sl not in seen_c:
                    seen_c.add(sl)
                    comps.append({"slug": sl, "name": c.get("name") or sl})
        it["companies"] = comps[:3]
        if it.get("status") not in ("fact", "expectation", "opinion"):
            it["status"] = "fact"
        for k, default in (("title_zh", ids[it["id"]]["title"]), ("summary", ids[it["id"]]["title"]), ("why", "")):
            if not isinstance(it.get(k), str) or not it[k].strip():
                it[k] = default
        checked.append(it)
    top = checked
    top.sort(key=lambda x: -x["score"])
    merged = out.get("merged", []) if isinstance(out, dict) else []
    return {"top": top[:TOP_N], "merged": [m for m in merged if isinstance(m, list)]}


def build_cards(top, cands, news_day):
    ids = {c["id"]: c for c in cands}
    cards, slugs = [], set(p.stem for p in (ROOT / "raw/news").glob("*.md"))
    for rank, it in enumerate(top, 1):
        c = ids[it["id"]]
        base = it.get("slug", "")
        base = base if is_slug(base) else "news-" + it["id"]
        slug = f"{news_day}-{base}"[:72]
        k = 2
        while slug in slugs:
            slug = f"{news_day}-{base}"[:68] + f"-{k}"
            k += 1
        slugs.add(slug)
        cards.append({**it, "slug": slug, "rank": rank, "date": news_day.isoformat(),
                      "source": c["source"], "url": c["url"], "original_title": c["title"]})
    return cards


def stage_plan(llm, cards, existing):
    view = [{"slug": c["slug"], "標題": c["title_zh"], "重點": c["summary"], "status": c["status"],
             "建議主題": c["topics"], "公司": [x["slug"] for x in c["companies"]]} for c in cards]
    out = llm.chat(PLAN_SYS, _j({"今日新聞卡": view, "現有頁面": existing}), task="plan")
    known = {e["page"] for e in existing}
    by_slug = {c["slug"]: c for c in cards}
    steps, covered = {}, set()
    for st in items(out, "steps"):
        page = str(st.get("page", "")).strip().strip("/")
        kind, _, slug = page.partition("/")
        if kind == "companies":
            slug = company_slug(slug)
            page = f"companies/{slug}"
        if kind == "topics" and slug not in TOPICS:
            continue
        if kind not in ("topics", "companies") or not is_slug(slug):
            continue
        action = "update" if page in known else "create"
        if kind == "topics" and action == "create":
            continue
        tl = [t for t in (st.get("timeline") or []) if isinstance(t, dict) and t.get("news") in by_slug and t.get("text")]
        if not tl:
            continue
        s = steps.setdefault(page, {"page": page, "action": action, "name": st.get("name") or slug,
                                    "reason": st.get("reason", ""), "timeline": []})
        for t in tl:
            if t["news"] not in {x["news"] for x in s["timeline"]}:
                s["timeline"].append({"news": t["news"], "text": t["text"].strip().rstrip("。")})
                covered.add(t["news"])
    skipped = [s for s in (items(out, "skipped") if isinstance(out, dict) and "skipped" in out else [])
               if s.get("news") in by_slug and s["news"] not in covered]
    # 保底：規劃漏掉的新聞，自動放進它的第一個主題頁
    for c in cards:
        if c["slug"] not in covered and c["slug"] not in {s["news"] for s in skipped}:
            page = f"topics/{c['topics'][0]}"
            s = steps.setdefault(page, {"page": page, "action": "update", "name": c["topics"][0],
                                        "reason": "規劃遺漏，系統自動補上", "timeline": []})
            s["timeline"].append({"news": c["slug"], "text": c["title_zh"]})
    return {"steps": list(steps.values()), "skipped": skipped}


def stage_state(llm, plan, cards, tools):
    by_slug = {c["slug"]: c for c in cards}
    jobs = []
    for st in plan["steps"]:
        cur = tools.call("read_page", page=st["page"])
        secs = sections(parse(cur)[1]) if cur else {}
        jobs.append({"page": st["page"], "目前最新狀態": secs.get("最新狀態", wiki.EMPTY_STATE),
                     "最近時間軸": secs.get("時間軸", "").splitlines()[:6],
                     "今天的新聞卡": [{"slug": t["news"], "標題": by_slug[t["news"]]["title_zh"],
                                  "重點": by_slug[t["news"]]["summary"], "status": by_slug[t["news"]]["status"]}
                                 for t in st["timeline"]]})
    states = {}
    for i in range(0, len(jobs), 6):         # 一次最多 6 頁，避免單次輸入太長
        out = llm.chat(STATE_SYS.format(rules=rules("最新狀態的寫法")), _j(jobs[i:i + 6]), task="state")
        for p in items(out, "pages"):
            if p.get("page") and isinstance(p.get("state"), str) and p["state"].strip():
                states[p["page"]] = p["state"].strip()
    entries = []
    for st in plan["steps"]:
        entries.append({"page": st["page"], "state": states.get(st["page"], ""), "timeline": st["timeline"]})
    return entries


def stage_review(llm, entries, cards):
    view_cards = [{"slug": c["slug"], "標題": c["title_zh"], "重點": c["summary"], "status": c["status"],
                   "原始標題": c["original_title"]} for c in cards]
    out = llm.chat(REVIEW_SYS, _j({"新聞卡": view_cards, "準備寫入": entries}), task="review")
    issues = [i for i in items(out, "issues") if i.get("page")]
    verdict = "pass" if not issues else "fail"
    return {"verdict": verdict, "issues": issues}


def stage_revise(llm, entries, review, cards):
    bad = {i["page"] for i in review["issues"]}
    todo = [e for e in entries if e["page"] in bad]
    view_cards = [{"slug": c["slug"], "標題": c["title_zh"], "重點": c["summary"], "status": c["status"]} for c in cards]
    out = llm.chat(REVISE_SYS, _j({"新聞卡": view_cards, "審查意見": review["issues"], "原稿": todo}), task="revise")
    fixed = {p["page"]: p for p in items(out, "pages") if p.get("page") in bad}
    new = []
    for e in entries:
        f = fixed.get(e["page"])
        if f:
            tl_fix = {t.get("news"): t.get("text") for t in (f.get("timeline") or []) if isinstance(t, dict) and t.get("text")}
            new_state = f.get("state") if isinstance(f.get("state"), str) and f["state"].strip() else e["state"]
            e = {"page": e["page"], "state": new_state.strip(),
                 "timeline": [{"news": t["news"], "text": (tl_fix.get(t["news"]) or t["text"]).strip().rstrip("。")}
                              for t in e["timeline"]]}
        new.append(e)
    return new


def enforce(entries, review, cards):
    """審查到最後一輪仍有問題：被點名的狀態句刪掉，被點名的時間軸改回新聞卡標題（最保守的寫法）。"""
    notes = []
    for e in entries:
        for it in review["issues"]:
            if it.get("page") != e["page"]:
                continue
            key = re.sub(r"\[\[.*", "", str(it.get("sentence", ""))).strip()[:12]
            if it.get("where") == "timeline":
                for t in e["timeline"]:
                    if t["news"] == it.get("news") or (key and key in t["text"]):
                        t["text"] = by_title(cards, t["news"])
                        notes.append(f"{e['page']}：時間軸「{key}…」審查未通過，改回新聞卡標題")
            elif key:
                sents = [x for x in re.split(r"(?<=[。！？])", e["state"]) if x.strip()]
                keep = [x for x in sents if key not in x]
                if len(keep) < len(sents):
                    notes.append(f"{e['page']}：刪掉審查未通過的句子「{key}…」")
                e["state"] = "".join(keep)
    return entries, notes


def precheck(entries, cards):
    """寫入前的程式檢查與清理：
    - 時間軸文字移除 [[連結]]、換行、全形直線（格式由系統統一加）
    - 最新狀態移除指到不存在頁面的連結、把條列合併成一段
    - 每句都要有存在的新聞卡引用，沒過的頁面只更新時間軸、保留舊狀態"""
    known = {c["slug"] for c in cards} | {p.stem for p in (ROOT / "raw/news").glob("*.md")}
    pages_known = {p.stem for p in (ROOT / "wiki/topics").glob("*.md")} | {p.stem for p in (ROOT / "wiki/companies").glob("*.md")}
    notes = []
    for e in entries:
        for t in e["timeline"]:
            txt = re.sub(r"\[\[[^\]]*\]\]|[｜|]", " ", t["text"])
            txt = re.sub(r"（\s*）|\(\s*\)", "", txt)               # 刪掉連結後留下的空括號
            t["text"] = re.sub(r"\s+", " ", txt).strip(" 。") or by_title(cards, t["news"])
        st = re.sub(r"^\s*[-*•]\s*", "", e["state"] or "", flags=re.M)
        st = re.sub(r"\s*\n+\s*", "", st)
        dropped = [l for l in links(st) if l not in known and l not in pages_known]
        for l in dropped:
            st = re.sub(r"\[\[" + re.escape(l) + r"(\|[^\]]*)?\]\]", "", st)
        if dropped:
            notes.append(f"{e['page']}：移除 {len(dropped)} 個不存在的連結")
        e["state"] = st.strip()
        sents = [s for s in re.split(r"(?<=[。！？])", e["state"]) if s.strip()]
        good = [s for s in sents if [l for l in links(s) if l in known]]
        if len(good) < len(sents):
            notes.append(f"{e['page']}：刪掉 {len(sents) - len(good)} 句沒有來源的句子")
        e["state"] = "".join(good).strip()
        if not e["state"]:
            notes.append(f"{e['page']}：沒有可用的句子，保留舊狀態")
    return notes


# ---------------------------------------------------------------- 寫入
def by_title(cards, slug):
    return next((c["title_zh"] for c in cards if c["slug"] == slug), slug)


def render_card(c, written=()):
    """written：這則新聞真的寫進去的頁面 slug（主題或公司），只連到存在的頁面。"""
    written = list(dict.fromkeys(written))
    comps = [w for w in written if w not in TOPICS]
    meta = {"title": c["title_zh"], "type": "news", "date": c["date"], "source": c["source"], "url": c["url"],
            "status": c["status"], "econ": c["econ"], "equity": c["equity"], "score": c["score"], "rank": c["rank"],
            "topics": c["topics"], "companies": comps, "summary": c["summary"]}
    status_zh = {"fact": "已發生", "expectation": "預期／預測", "opinion": "評論／看法"}[c["status"]]
    body = (f"## 一句話重點\n\n{c['summary']}\n\n## 為什麼重要\n\n{c['why']}\n\n"
            f"## 原始報導\n\n- 原標題：{c['original_title']}\n- 媒體：{c['source']}（{c['date']}）\n"
            f"- 連結：<{c['url']}>\n- 性質：{status_zh}\n\n"
            f"## 寫進了哪些頁面\n\n" + ("、".join(f"[[{t}]]" for t in written) or "—") + "\n")
    return dump(meta, body)


def render_brief(brief_date, cards, plan):
    pages_of = {}
    for st in plan["steps"]:
        for t in st["timeline"]:
            pages_of.setdefault(t["news"], []).append(st["page"].split("/")[1])
    meta = {"title": f"{brief_date} 台美財經早報", "type": "brief", "date": brief_date.isoformat(),
            "summary": f"整理 {cards[0]['date']} 的新聞，依經濟與股市影響排序 {len(cards)} 則"}
    rows = ["| # | 新聞 | 經濟 | 股市 | 性質 |", "|---|---|---|---|---|"]
    status_zh = {"fact": "已發生", "expectation": "預期", "opinion": "看法"}
    for c in cards:
        rows.append(f"| {c['rank']} | [[{c['slug']}]] | {c['econ']} | {c['equity']} | {status_zh[c['status']]} |")
    parts = ["## 今日排行\n\n" + "\n".join(rows)]
    for c in cards:
        rel = "、".join(f"[[{p}]]" for p in pages_of.get(c["slug"], []))
        parts.append(f"### {c['rank']}. {c['title_zh']}\n\n**重點**：{c['summary']}\n\n**為什麼重要**：{c['why']}\n\n"
                     f"[[{c['slug']}|新聞卡]] · [原文]({c['url']})（{c['source']}） · 相關頁面：{rel or '—'}")
    parts.append(f"## Agent 執行紀錄\n\n[[run-{brief_date}|查看今天 Agent 的規劃、審查與 lint 結果]]")
    return dump(meta, "\n\n".join(parts))


def apply_page(entry, step, cards_by_slug, news_day):
    path = ROOT / "wiki" / f"{entry['page']}.md"
    if path.exists():
        meta, body = parse(path.read_text(encoding="utf-8"))
    else:
        name = step.get("name") or entry["page"].split("/")[1]
        meta, body = parse(wiki.topic_page(name, f"{name} 的重大新聞、財報與事件", "company"))
    secs = sections(body)
    for k in ["最新狀態", "時間軸", "狀態演變"]:
        secs.setdefault(k, "")
    # 時間軸：新的放最上面，同一則新聞不重複寫
    old_lines = [l for l in secs["時間軸"].splitlines() if l.strip()]
    have = set(links("\n".join(old_lines)))
    new_lines = [f"- {cards_by_slug[t['news']]['date']}｜{t['text']}（[[{t['news']}]]）"
                 for t in entry["timeline"] if t["news"] not in have]
    all_lines = new_lines + old_lines
    all_lines.sort(key=lambda l: l[2:12], reverse=True)          # 依日期新到舊（補跑舊日子時順序也正確）
    secs["時間軸"] = "\n".join(all_lines)
    # 最新狀態：舊的不直接丟掉，移到「狀態演變」；補跑較舊的日子時不覆蓋較新的狀態
    old_state = secs["最新狀態"].strip()
    prev_upd = meta.get("updated", "-")
    state_date = max(re.findall(r"\[\[(\d{4}-\d{2}-\d{2})-", old_state) or [""])
    newer_exists = state_date > news_day.isoformat()       # 舊狀態引用的新聞比今天的還新，才不覆蓋
    if entry["state"] and entry["state"] != old_state and not newer_exists:
        if old_state and old_state != wiki.EMPTY_STATE:
            hist = [l for l in secs["狀態演變"].splitlines() if l.strip()]
            hist.insert(0, f"- **截至 {meta.get('updated', '-')}**：{old_state}")
            secs["狀態演變"] = "\n".join(hist[:12])
        secs["最新狀態"] = entry["state"]
    meta["updated"] = max(news_day.isoformat(), prev_upd if prev_upd not in ("-", "") else "")
    meta["news_count"] = len([l for l in secs["時間軸"].splitlines() if l.strip()])
    return dump(meta, join_sections(secs))


# ---------------------------------------------------------------- 一天的流程
def load_day(brief_date):
    """讀回某天已經跑完的結果（重跑同一天不會重複產生新聞卡）。"""
    rundir = ROOT / "runs" / brief_date.isoformat()
    rd = lambda n, d=None: json.loads((rundir / n).read_text(encoding="utf-8")) if (rundir / n).exists() else d
    summ = rd("summary.json", {})
    reviews = [rd(f"review-{i}.json") for i in (1, 2) if rd(f"review-{i}.json")]
    drafts = sorted(rundir.glob("draft-*.json"))
    cards = []
    for p in sorted((ROOT / "raw/news").glob(f"{brief_date - dt.timedelta(days=1)}-*.md")):
        meta, _ = parse(p.read_text(encoding="utf-8"))
        cards.append({"slug": p.stem, "rank": int(meta.get("rank", 0)), "title_zh": meta.get("title"),
                      "source": meta.get("source"), "econ": meta.get("econ"), "equity": meta.get("equity"),
                      "score": meta.get("score"), "status": meta.get("status"), "topics": meta.get("topics")})
    lint = {"errors": [], "warnings": [], "stats": wiki.lint().get("stats")}
    return {"brief_date": brief_date.isoformat(), "status": summ.get("status", "published"),
            "candidates": rd("candidates.json", []), "cards": sorted(cards, key=lambda c: c["rank"]),
            "plan": rd("plan.json", {"steps": [], "skipped": []}), "reviews": reviews,
            "entries": json.loads(drafts[-1].read_text(encoding="utf-8")) if drafts else [],
            "precheck": [], "lint": lint, "loaded": True}


def run_day(brief_date, llm, log=print, fetch=None, max_review_rounds=2):
    if (ROOT / "briefs" / f"{brief_date}.md").exists():
        log(f"⏭️ {brief_date} 的早報已經存在，直接讀取當天的結果（新聞卡建立後不修改，所以不重跑）")
        return load_day(brief_date)
    t_start = time.time()
    news_day = brief_date - dt.timedelta(days=1)
    rundir = ROOT / "runs" / brief_date.isoformat()
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / "trace.jsonl").write_text("", encoding="utf-8")
    tools = Tools(rundir / "trace.jsonl", log=log, fetch=fetch)
    save = lambda name, obj: (rundir / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    calls_before = len(llm.calls)
    res = {"brief_date": brief_date.isoformat(), "news_day": news_day.isoformat()}

    log(f"📰 {brief_date} 早報（整理 {news_day} 的新聞）")
    cands = tools.call("fetch_news", day=news_day)
    save("candidates.json", cands)
    res["candidates"] = cands
    log(f"  1. 收集：{len(cands)} 則候選新聞")
    if len(cands) < 3:
        res["status"] = "skipped"
        _report(rundir, res, [], {"steps": [], "skipped": []}, [], {"errors": [], "warnings": []}, llm, calls_before, t_start, tools)
        log("  候選新聞太少，今天跳過")
        return res

    rank = stage_rank(llm, cands)
    save("rank.json", rank)
    cards = build_cards(rank["top"], cands, news_day)
    res["cards"] = cards
    if not cards:
        res["status"] = "skipped"
        _report(rundir, res, [], {"steps": [], "skipped": []}, [], {"errors": [], "warnings": []}, llm, calls_before, t_start, tools)
        log("  ⚠️ 模型的排序結果對不上候選新聞，這天先跳過（之後重跑 backfill 會再試一次）")
        return res
    log(f"  2. 排序：合併 {sum(len(m) - 1 for m in rank['merged'] if isinstance(m, list))} 則重複，選出 {len(cards)} 則")

    existing = tools.call("list_pages")
    plan = stage_plan(llm, cards, existing)
    save("plan.json", plan)
    res["plan"] = plan
    log(f"  3. 規劃：更新 {sum(s['action'] == 'update' for s in plan['steps'])} 頁、新建 {sum(s['action'] == 'create' for s in plan['steps'])} 頁")

    entries = stage_state(llm, plan, cards, tools)
    save("draft-0.json", entries)
    reviews = []
    for r in range(1, max_review_rounds + 1):
        rv = stage_review(llm, entries, cards)
        save(f"review-{r}.json", rv)
        reviews.append(rv)
        verdict_txt = "通過" if rv["verdict"] == "pass" else "退回 %d 個問題" % len(rv["issues"])
        log(f"  4. 審查第 {r} 輪：{verdict_txt}")
        if rv["verdict"] == "pass":
            break
        entries = stage_revise(llm, entries, rv, cards)
        save(f"draft-{r}.json", entries)
    res["reviews"] = reviews
    if reviews and reviews[-1]["verdict"] == "fail":
        entries, notes = enforce(entries, reviews[-1], cards)
    else:
        notes = []
    res["precheck"] = notes + precheck(entries, cards)
    res["entries"] = entries

    # 寫入（先備份，lint 沒過就還原）
    by_slug = {c["slug"]: c for c in cards}
    step_of = {s["page"]: s for s in plan["steps"]}
    written = {}
    for st in plan["steps"]:
        for t in st["timeline"]:
            written.setdefault(t["news"], []).append(st["page"].split("/")[1])
    files = {f"raw/news/{c['slug']}.md": render_card(c, written.get(c["slug"], [])) for c in cards}
    files[f"briefs/{brief_date}.md"] = render_brief(brief_date, cards, plan)
    for e in entries:
        files[f"wiki/{e['page']}.md"] = apply_page(e, step_of[e["page"]], by_slug, news_day)
    backup = {p: (ROOT / p).read_text(encoding="utf-8") if (ROOT / p).exists() else None for p in files}
    for p, text in files.items():
        tools.call("write_file", path=p, text=text)
    res["status"] = "published"
    _report(rundir, res, cards, plan, reviews, {"errors": [], "warnings": []}, llm, calls_before, t_start, tools)
    lint = tools.call("run_lint", only_files=set(files) | {f"runs/{brief_date}/report.md"})
    res["lint"] = lint
    if lint["errors"]:
        for p, old in backup.items():
            if old is None:
                (ROOT / p).unlink(missing_ok=True)
            else:
                (ROOT / p).write_text(old, encoding="utf-8")
        res["status"] = "blocked"
        log(f"  5. lint：{len(lint['errors'])} 個錯誤 → 今天不發布，已還原，等人工檢查")
        for err in lint["errors"][:3]:
            log(f"     · {err}")
    else:
        log(f"  5. lint：通過（有來源的敘述 {lint['stats']['sourced']}/{lint['stats']['statements']}）")
    _report(rundir, res, cards, plan, reviews, lint, llm, calls_before, t_start, tools)
    _log(res, cards, plan)
    wiki.build()
    return res


def _report(rundir, res, cards, plan, reviews, lint, llm, calls_before, t_start, tools):
    calls = llm.calls[calls_before:] if hasattr(llm, "calls") else []
    tok = sum((c.get("prompt_tokens") or 0) + (c.get("completion_tokens") or 0) for c in calls)
    models = sorted({c["model"] for c in calls})
    status_zh = {"published": "✅ 已發布", "blocked": "⛔ lint 未通過，未發布", "skipped": "⏭️ 跳過（新聞太少或排序失敗）"}[res["status"]]
    meta = {"title": f"{res['brief_date']} Agent 執行紀錄", "type": "run", "date": res["brief_date"],
            "summary": f"{status_zh}｜候選 {len(res.get('candidates', []))} 則 → 早報 {len(cards)} 則"}
    lines = [f"## 結果\n\n- 狀態：{status_zh}\n- 候選新聞：{len(res.get('candidates', []))} 則\n- 早報：{len(cards)} 則"
             + (f"（[[brief-{res['brief_date']}]]）" if res["status"] == "published" else "")
             + f"\n- 模型：{'、'.join(models) or '—'}；呼叫 {len(calls)} 次，約 {tok:,} tokens\n- 耗時：{time.time() - t_start:.0f} 秒"]
    if plan["steps"]:
        rows = ["| 頁面 | 動作 | 寫入幾則 | 理由 |", "|---|---|---|---|"]
        for s in plan["steps"]:
            rows.append(f"| {s['page']} | {'新建' if s['action'] == 'create' else '更新'} | {len(s['timeline'])} | {safe_text(s['reason'])[:40]} |")
        lines.append("## 1. 規劃（Planning）：今日 ingest 計畫\n\n" + "\n".join(rows))
        if plan["skipped"]:
            lines.append("跳過：" + "；".join(f"{s['news']}（{safe_text(s.get('reason', ''))}）" for s in plan["skipped"]))
    if reviews:
        rv_lines = []
        for i, rv in enumerate(reviews, 1):
            rv_lines.append(f"**第 {i} 輪：{'通過' if rv['verdict'] == 'pass' else '退回'}**")
            for it in rv["issues"]:
                rv_lines.append(f"- `{safe_text(it.get('page'))}`（{safe_text(it.get('where', ''))}）「{safe_text(it.get('sentence', ''))[:60]}」→ "
                                f"{safe_text(it.get('problem', ''))}；建議：{safe_text(it.get('fix', ''))}")
        if res.get("precheck"):
            rv_lines.append("**程式檢查**：" + "；".join(safe_text(x) for x in res["precheck"]))
        lines.append("## 2. 審查（Reflection）\n\n" + "\n".join(rv_lines))
    lint_txt = "通過" if not lint["errors"] else "\n".join(f"- {e}" for e in lint["errors"][:20])
    if lint.get("warnings"):
        lint_txt += "\n\n警告：\n" + "\n".join(f"- {w}" for w in lint["warnings"][:10])
    lines.append(f"## 3. 自動檢查（lint）\n\n{lint_txt}")
    if tools.events:
        rows = ["| 時間 | 工具 | 參數 | 結果 |", "|---|---|---|---|"]
        for ev in tools.events:
            rows.append(f"| {ev['time']} | `{ev['tool']}` | {', '.join(f'{k}={v}' for k, v in ev['args'].items() if k != 'text')[:50]} | {ev['result'][:40]} |")
        lines.append("## 4. 工具呼叫（Tool Use）\n\n" + "\n".join(rows))
    if calls:
        rows = ["| 任務 | 模型 | 輸入 tokens | 輸出 tokens | 秒 |", "|---|---|---|---|---|"]
        for c in calls:
            rows.append(f"| {c['task']} | {c['model'].split(':')[-1]} | {c.get('prompt_tokens') or '-'} | {c.get('completion_tokens') or '-'} | {c['seconds']} |")
        lines.append("## 5. 模型呼叫\n\n" + "\n".join(rows))
    (rundir / "report.md").write_text(dump(meta, "\n\n".join(lines)), encoding="utf-8")
    (rundir / "summary.json").write_text(json.dumps(
        {"status": res["status"], "candidates": len(res.get("candidates", [])), "cards": len(cards),
         "pages": len(plan["steps"]), "review_rounds": len(reviews),
         "review_issues": sum(len(r["issues"]) for r in reviews), "lint_errors": len(lint["errors"]),
         "models": models, "llm_calls": len(calls), "tokens": tok}, ensure_ascii=False, indent=1), encoding="utf-8")


def _log(res, cards, plan):
    p = ROOT / "wiki/log.md"
    meta, body = parse(p.read_text(encoding="utf-8"))
    status_zh = {"published": "發布", "blocked": "未發布（lint 錯誤）", "skipped": "跳過"}[res["status"]]
    entry = (f"\n\n## [{res['brief_date']}] daily | {status_zh}\n"
             f"- 候選 {len(res.get('candidates', []))} 則 → 早報 {len(cards)} 則\n"
             f"- 更新頁面：{'、'.join(s['page'] for s in plan['steps']) or '—'}\n"
             f"- 紀錄：[[run-{res['brief_date']}]]")
    p.write_text(dump(meta, body.rstrip() + entry), encoding="utf-8")
