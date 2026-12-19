"""知識庫的建立（init）、目錄與網站資料（build）、健康檢查（lint）。"""
import datetime as dt
import json
import re
from collections import Counter

from .config import ROOT, SEED_COMPANIES, TOPICS
from .pages import dump, is_slug, links, parse, sections

EMPTY_STATE = "（尚無資料）"
TIMELINE_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2})｜(.+)（\[\[([a-z0-9-]+)\]\]）$")


def topic_page(title, desc, kind="topic"):
    meta = {"title": title, "type": kind, "summary": desc, "updated": "-", "news_count": 0}
    body = f"## 最新狀態\n\n{EMPTY_STATE}\n\n## 時間軸\n\n## 狀態演變\n"
    return dump(meta, body)


def init():
    """第一次使用：建立主題頁與種子公司頁（已存在的不覆蓋）。"""
    for d in ["raw/news", "briefs", "wiki/topics", "wiki/companies", "runs", "data"]:
        (ROOT / d).mkdir(parents=True, exist_ok=True)
    for slug, (title, desc) in TOPICS.items():
        p = ROOT / "wiki/topics" / f"{slug}.md"
        if not p.exists():
            p.write_text(topic_page(title, desc), encoding="utf-8")
    for slug, name in SEED_COMPANIES.items():
        p = ROOT / "wiki/companies" / f"{slug}.md"
        if not p.exists():
            p.write_text(topic_page(name, f"{name} 的重大新聞、財報與事件", "company"), encoding="utf-8")
    log = ROOT / "wiki/log.md"
    if not log.exists():
        log.write_text(dump({"title": "工作日誌", "type": "meta", "summary": "Agent 每天做了什麼（只能往後加）"}, ""), encoding="utf-8")


# ---------------------------------------------------------------- 掃描所有頁面
def all_pages():
    pages = []
    groups = [("raw/news", "news"), ("briefs", "brief"), ("wiki/topics", "topic"), ("wiki/companies", "company")]
    for folder, kind in groups:
        for p in sorted((ROOT / folder).glob("*.md")):
            meta, body = parse(p.read_text(encoding="utf-8"))
            slug = p.stem if kind not in ("brief",) else f"brief-{p.stem}"
            pages.append({"slug": slug, "path": str(p.relative_to(ROOT)), "type": meta.get("type", kind),
                          "meta": meta, "body": body})
    for p in sorted((ROOT / "runs").glob("*/report.md")):
        meta, body = parse(p.read_text(encoding="utf-8"))
        pages.append({"slug": f"run-{p.parent.name}", "path": str(p.relative_to(ROOT)), "type": "run", "meta": meta, "body": body})
    for extra, slug in [("wiki/log.md", "log"), ("AGENTS.md", "agents")]:
        p = ROOT / extra
        if p.exists():
            meta, body = parse(p.read_text(encoding="utf-8"))
            pages.append({"slug": slug, "path": extra, "type": "meta", "meta": meta, "body": body})
    return pages


# ---------------------------------------------------------------- build
def build():
    pages = all_pages()
    index = []
    for pg in pages:
        m = pg["meta"]
        index.append({k: v for k, v in {
            "slug": pg["slug"], "path": pg["path"], "type": pg["type"],
            "title": m.get("title", pg["slug"]), "summary": m.get("summary", ""),
            "date": m.get("date", ""), "updated": m.get("updated", ""), "source": m.get("source", ""),
            "score": m.get("score", ""), "status": m.get("status", ""), "rank": m.get("rank", ""),
            "topics": m.get("topics", []), "companies": m.get("companies", []),
            "news_count": m.get("news_count", ""),
            "state": (re.sub(r"\[\[[^\]]+\]\]", "", sections(pg["body"]).get("最新狀態", ""))[:120]
                      if pg["type"] in ("topic", "company") else ""),
        }.items() if v not in ("", [], None)})
    (ROOT / "pages.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")

    # 知識庫成長統計（網站首頁的圖表）
    news = [p for p in pages if p["type"] == "news"]
    per_day = Counter(p["meta"].get("date", "") for p in news)
    days = sorted(d for d in per_day if d)
    cum, growth = 0, []
    timeline_lines = Counter()
    for p in pages:
        if p["type"] in ("topic", "company"):
            for line in sections(p["body"]).get("時間軸", "").splitlines():
                m = TIMELINE_RE.match(line.strip())
                if m:
                    timeline_lines[m.group(1)] += 1
    tl_cum = 0
    for d in days:
        cum += per_day[d]
        tl_cum += timeline_lines.get(d, 0)
        growth.append({"date": d, "news": per_day[d], "news_total": cum, "timeline_total": tl_cum})
    stats = {
        "built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "news": len(news), "briefs": sum(p["type"] == "brief" for p in pages),
        "topics": sum(p["type"] == "topic" for p in pages), "companies": sum(p["type"] == "company" for p in pages),
        "runs": sum(p["type"] == "run" for p in pages), "growth": growth,
    }
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data/stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")

    # wiki/index.md：給人與問答 Agent 看的目錄
    lines = ["---", "title: 目錄", "type: meta", "summary: 自動產生，請勿手改", "---", ""]
    for kind, label in [("topic", "主題頁"), ("company", "公司頁"), ("brief", "每日早報")]:
        lines.append(f"## {label}\n")
        items = [p for p in pages if p["type"] == kind]
        if kind == "brief":
            items = sorted(items, key=lambda p: p["slug"], reverse=True)
        for p in items:
            m = p["meta"]
            extra = f"（{m.get('news_count', 0)} 則，更新 {m.get('updated', '-')}）" if kind != "brief" else ""
            lines.append(f"- [[{p['slug']}]] {m.get('title', '')}{extra}：{m.get('summary', '')}")
        lines.append("")
    (ROOT / "wiki/index.md").write_text("\n".join(lines), encoding="utf-8")
    return stats


# ---------------------------------------------------------------- lint
def lint(only_files=None):
    """回傳 {'errors': [...], 'warnings': [...], 'stats': {...}}。

    ERROR（不能發布）：
      ① 主題／公司頁「最新狀態」的每一句都要有 [[新聞卡]] 引用
      ② 時間軸每一行格式為「- 日期｜內容（[[新聞卡]]）」，而且日期要和新聞卡一致
      ③ 所有 [[連結]] 都要指到存在的頁面
      ④ 新聞卡必要欄位齊全（title、date、source、url、status、score）
    WARNING：主題頁超過 30 天沒更新、新聞卡沒有被任何頁面引用
    """
    pages = all_pages()
    by_slug = {p["slug"]: p for p in pages}
    errors, warnings = [], []
    sourced = total = 0
    referenced = set()

    def scope(p):
        return only_files is None or p["path"] in only_files

    for p in pages:
        if p["type"] == "meta":          # AGENTS.md 等說明文件裡的 [[slug]] 是範例，不檢查
            continue
        if not scope(p):
            for l in links(p["body"]):
                referenced.add(l)
            continue
        where = p["path"]
        for l in links(p["body"]):
            referenced.add(l)
            if l not in by_slug:
                errors.append(f"{where}：連結 [[{l}]] 指到不存在的頁面")
        if p["type"] == "news":
            for k in ["title", "date", "source", "url", "status", "score"]:
                if not p["meta"].get(k):
                    errors.append(f"{where}：新聞卡缺少欄位 {k}")
            if p["meta"].get("status") not in ("fact", "expectation", "opinion"):
                errors.append(f"{where}：status 必須是 fact / expectation / opinion")
        if p["type"] in ("topic", "company"):
            secs = sections(p["body"])
            state = secs.get("最新狀態", "").strip()
            if state and state != EMPTY_STATE:
                for sent in [s.strip() for s in re.split(r"(?<=[。！？])", state) if s.strip()]:
                    total += 1
                    cites = [l for l in links(sent) if by_slug.get(l, {}).get("type") == "news"]
                    if cites:
                        sourced += 1
                    else:
                        errors.append(f"{where}：最新狀態的句子沒有新聞卡來源：「{sent[:40]}」")
            for line in secs.get("時間軸", "").splitlines():
                line = line.strip()
                if not line:
                    continue
                total += 1
                m = TIMELINE_RE.match(line)
                if not m:
                    errors.append(f"{where}：時間軸格式錯誤：「{line[:50]}」")
                    continue
                card = by_slug.get(m.group(3))
                if not card or card["type"] != "news":
                    errors.append(f"{where}：時間軸引用的新聞卡不存在：{m.group(3)}")
                    continue
                sourced += 1
                if card["meta"].get("date") != m.group(1):
                    errors.append(f"{where}：時間軸日期 {m.group(1)} 和新聞卡日期 {card['meta'].get('date')} 不一致")
            upd = p["meta"].get("updated", "-")
            if upd not in ("-", "") and (dt.date.today() - dt.date.fromisoformat(upd)).days > 30:
                warnings.append(f"{where}：超過 30 天沒有更新")
    for p in pages:
        if p["type"] == "news" and p["slug"] not in referenced and scope(p):
            warnings.append(f"{p['path']}：新聞卡沒有被任何頁面引用")
    return {"errors": errors, "warnings": warnings,
            "stats": {"statements": total, "sourced": sourced,
                      "sourced_ratio": round(sourced / total, 3) if total else None}}


# ---------------------------------------------------------------- repair
def safe_links(text, known):
    """保留指到存在頁面的 [[連結]]；其餘（含被截斷的）改成「…」純文字。"""
    keep = []

    def hold(m):
        if m.group(1) in known:
            keep.append(m.group(0))
            return f"\u0000{len(keep) - 1}\u0000"
        return "「" + m.group(1) + "」"
    text = re.sub(r"\[\[([a-z0-9-]+)(?:\|[^\]\[]*)?\]\]", hold, text)
    text = text.replace("[[", "「").replace("]]", "」")
    return re.sub(r"\u0000(\d+)\u0000", lambda m: keep[int(m.group(1))], text)


def merge_company(old, new):
    """把公司頁 old 合併進 new，並把所有 [[old]] 改成 [[new]]。"""
    po, pn = ROOT / "wiki/companies" / f"{old}.md", ROOT / "wiki/companies" / f"{new}.md"
    if not po.exists():
        return False
    mo, bo = parse(po.read_text(encoding="utf-8"))
    if pn.exists():
        mn, bn = parse(pn.read_text(encoding="utf-8"))
    else:
        mn, bn = mo, bo
    so, sn = sections(bo), sections(bn)
    lines = [l for l in (sn.get("時間軸", "") + "\n" + so.get("時間軸", "")).splitlines() if l.strip()]
    sn["時間軸"] = "\n".join(dict.fromkeys(lines))
    if sn.get("最新狀態", EMPTY_STATE).strip() in ("", EMPTY_STATE):
        sn["最新狀態"] = so.get("最新狀態", EMPTY_STATE)
    from .pages import join_sections
    pn.write_text(dump(mn, join_sections(sn)), encoding="utf-8")
    po.unlink()
    for folder in ["raw/news", "briefs", "wiki/topics", "wiki/companies", "runs"]:
        for f in (ROOT / folder).rglob("*.md"):
            t = f.read_text(encoding="utf-8")
            t2 = re.sub(rf"\[\[{re.escape(old)}(\|[^\]]*)?\]\]", lambda m: f"[[{new}{m.group(1) or ''}]]", t)
            t2 = re.sub(rf"(companies: \[.*?)\b{re.escape(old)}\b", rf"\g<1>{new}", t2)
            if t2 != t:
                f.write_text(t2, encoding="utf-8")
    return True


def repair():
    """整理既有資料：合併重複公司頁、時間軸依日期排序、重算 updated／news_count、清掉執行紀錄裡的壞連結。"""
    from .config import COMPANY_ALIASES
    from .pages import join_sections
    notes = []
    for old in [p.stem for p in (ROOT / "wiki/companies").glob("*.md")]:
        new = COMPANY_ALIASES.get(old)
        if new and new != old and merge_company(old, new):
            notes.append(f"合併公司頁 {old} → {new}")
    for folder in ["wiki/topics", "wiki/companies"]:
        for f in (ROOT / folder).glob("*.md"):
            meta, body = parse(f.read_text(encoding="utf-8"))
            secs = sections(body)
            lines = [l.strip() for l in secs.get("時間軸", "").splitlines() if l.strip()]
            lines = sorted(dict.fromkeys(lines), key=lambda l: l[2:12], reverse=True)
            lines = [re.sub(r" 預期（\[\[", "（預期）（[[", l) for l in lines]
            secs["時間軸"] = "\n".join(lines)
            dates = [l[2:12] for l in lines if TIMELINE_RE.match(l)]
            meta["updated"] = max(dates) if dates else meta.get("updated", "-")
            meta["news_count"] = len(lines)
            new_text = dump(meta, join_sections(secs))
            if new_text != f.read_text(encoding="utf-8"):
                f.write_text(new_text, encoding="utf-8")
                notes.append(f"整理 {f.relative_to(ROOT)}")
    known = {p["slug"] for p in all_pages()}
    for f in (ROOT / "runs").glob("*/report.md"):
        t = f.read_text(encoding="utf-8")
        meta, body = parse(t)
        body2 = safe_links(body, known)
        if body2 != body:
            f.write_text(dump(meta, body2), encoding="utf-8")
            notes.append(f"清理 {f.relative_to(ROOT)}")
    build()
    return notes
