"""產生 notebooks/finance_morning_brief_wiki.ipynb（改內容請改這裡再重新執行）。"""
import json
from pathlib import Path

cells = []


def md(s):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": s.strip("\n")})


def code(s):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s.strip("\n")})


md("""
# 📰 財經早報 Wiki：會自己長大的台美市場知識庫

每天由 AI Agent 收集台美財經新聞 → 排出 10 則早報 → 規劃並寫進知識庫（主題頁、公司頁）→ 審查員退回修改 → lint 檢查 → 發布到網站。
累積幾週後，可以在主題頁看到一個議題一路怎麼演變，也可以用問答介面問問題，得到有日期、有來源的回答。

| | 連結 |
|---|---|
| 🌐 網站（每日早報、主題頁、Agent 紀錄） | https://112305003-aa.github.io/morning-brief-wiki/ |
| 💻 GitHub | https://github.com/112305003-aa/morning-brief-wiki |
| 📘 規則手冊 | AGENTS.md |

**使用前準備**：左側 🔑「密鑰」新增兩個 Secret，並打開「筆記本存取權」：
- `Groq`：Groq 的 API key（必填）
- `Github`：GitHub fine-grained token，只給這個 repo 的 Contents 讀寫權限（第 4 部分推回 GitHub 用）
- `Gemini`（選填）：Google AI Studio 的 API key，Groq 每日額度用完時自動改用 Gemini

> 如果你的密鑰名稱不同，改下面「0. 安裝與設定」第二格的名稱即可。

**模型**：aisuite → Groq `openai/gpt-oss-120b`；每日額度用完會依序改用 `gpt-oss-20b` → Gemini（有設定時）→ Groq 其他模型。
""")

md("## 0. 安裝與設定")
code("""
import os
REPO = "112305003-aa/morning-brief-wiki"      # ← 換成自己的 repo
DIR = "/content/morning-brief-wiki"
if not os.path.exists(DIR):
    !git clone -q https://github.com/{REPO}.git {DIR}
%cd {DIR}
!git pull -q
!pip -q install -r requirements.txt
""")
code("""
from google.colab import userdata
os.environ["GROQ_API_KEY"] = (userdata.get("Groq") or "").strip()      # ← Colab 密鑰名稱
try:
    os.environ["GEMINI_API_KEY"] = (userdata.get("Gemini") or "").strip()   # 選填：Groq 額度用完時的備援
except Exception:
    pass
GH_TOKEN = None
for name in ("Github", "GitHub", "GH_TOKEN"):           # ← Colab 密鑰名稱（大小寫不同都試）
    try:
        GH_TOKEN = (userdata.get(name) or "").strip() or None
        if GH_TOKEN:
            break
    except Exception:
        pass
print("Groq key：", "已設定" if os.environ["GROQ_API_KEY"] else "❌ 沒有設定")
print("GitHub token：", "已設定" if GH_TOKEN else "沒有（第 4 部分無法推回 GitHub）")
print("Gemini key（備援）：", "已設定" if os.environ.get("GEMINI_API_KEY") else "沒有（只用 Groq）")
""")

md("""
## 1. 測試模型連線
""")
code("""
import json, datetime as dt, pandas as pd
from mbw.llm import LLM
from mbw import wiki, agent, run

pd.set_option("display.max_colwidth", 80)
llm = LLM()                                    # ← 想換模型：LLM(models=["groq:llama-3.3-70b-versatile"])
print("可用的模型（依序備援）：", llm.models)
r = llm.chat("你是測試助理，只輸出 JSON。", '請回 {"ok": true, "msg": "一句繁中問候"}', task="test")
print(r, "｜", llm.calls[-1])
""")

md("""
## 2. 跑一天：一步一步看 Agent 怎麼處理今天的新聞

`run_day(今天)` 會整理**昨天**的新聞。每一步的中間結果都存在 `runs/<日期>/`，下面幾格把它們攤開來看。
""")
code("""
wiki.init()                                    # 第一次會建立 12 個主題頁、2 個公司頁
TODAY = run.today_tw()                         # ← 想看別天：dt.date(2026, 12, 10)
res = agent.run_day(TODAY, llm)
""")
md("### 2-1 收集（Tool Use）：Google News 日期搜尋抓到的候選新聞")
code("""
df = pd.DataFrame(res["candidates"])
print(f"共 {len(df)} 則（中文 {sum(df.lang=='zh')}、英文 {sum(df.lang=='en')}）")
df[["source", "title", "query"]].head(30)
""")
md("### 2-2 排序：模型依 AGENTS.md 的評分標準打分，選出 10 則")
code("""
pd.DataFrame(res["cards"])[["rank", "title_zh", "source", "econ", "equity", "score", "status", "topics"]]
""")
md("### 2-3 規劃（Planning）：今日 ingest 計畫（先產計畫，再逐項執行）")
code("""
rows = [{"頁面": s["page"], "動作": s["action"], "寫入幾則": len(s["timeline"]), "理由": s["reason"],
         "時間軸": " / ".join(t["text"] for t in s["timeline"])} for s in res["plan"]["steps"]]
pd.DataFrame(rows)
""")
md("### 2-4 審查（Reflection）：審查員退回了什麼、修改後的結果")
code("""
for i, rv in enumerate(res["reviews"], 1):
    print(f"── 第 {i} 輪：{'通過' if rv['verdict']=='pass' else '退回'}")
    for it in rv["issues"]:
        print(f"   [{it.get('page')}] {it.get('sentence','')[:60]}\\n     問題：{it.get('problem')}\\n     建議：{it.get('fix')}")
print("\\n程式檢查：", res["precheck"] or "全部句子都有來源")
for e in res["entries"][:3]:
    print(f"\\n▶ {e['page']} 最新狀態：\\n{e['state']}")
""")
md("### 2-5 lint 與發布結果")
code("""
print("狀態：", res["status"])
print("lint：", res["lint"]["errors"] or "沒有錯誤", "｜", res["lint"]["stats"])
print(open(f"runs/{TODAY}/report.md", encoding="utf-8").read()[:1500])
""")

md("""
## 3. 回補過去 21 天，讓知識庫「長大」

用 Google News 的日期搜尋一天天補跑。已完成的日子會自動跳過，中斷後重新執行這格就會接著跑。
Groq 免費額度有每分鐘與每日上限：觸發每分鐘限速會自動等待；120b 的每日額度用完會自動換模型，全部用完就停下來，隔天再跑這格。
""")
code("""
DAYS = 21                                       # ← 回補幾天
results = run.backfill(days=DAYS, llm=llm)
pd.DataFrame([{"日期": r["brief_date"], "狀態": r["status"], "候選": len(r.get("candidates", [])),
               "早報": len(r.get("cards", [])), "審查輪數": len(r.get("reviews", []))} for r in results])
""")

md("## 4. 檢查知識庫、推回 GitHub（網站會自動更新）")
code("""
stats = wiki.build()
lint = wiki.lint()
print(f"新聞卡 {stats['news']} 張｜早報 {stats['briefs']} 份｜主題頁 {stats['topics']}｜公司頁 {stats['companies']}")
print("lint 錯誤：", len(lint["errors"]), "｜警告：", len(lint["warnings"]), "｜有來源的敘述：", lint["stats"])
pd.DataFrame(stats["growth"]).tail(25)
""")
code("""
import subprocess
def sh(cmd):
    out = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print((out.stdout + out.stderr).replace(GH_TOKEN or "§", "***"))
sh('git config user.name "morning-brief-agent" && git config user.email "morning-brief-agent@users.noreply.github.com"')
sh(f'git add -A && git commit -qm "daily: {run.today_tw()} 早報與知識庫更新" || echo 沒有新的變更')
if GH_TOKEN:
    url = f"https://x-access-token:{GH_TOKEN}@github.com/{REPO}.git"
    sh(f"git pull -q --rebase {url} main")       # 先拿回 GitHub Actions 可能推上去的新內容
    sh(f"git push -q {url} HEAD:main")
    print("✅ 已推送，約 1 分鐘後網站更新：https://112305003-aa.github.io/morning-brief-wiki/")
""")

md("""
## 5. 不同情境測試：問答 Agent

每題都讓 Agent 自己決定要查哪些頁面，再檢查：有沒有引用、引用的新聞卡是否存在、查了幾步。
包含知識庫外的問題（應該回答「沒有」）與預測行情的問題（應該拒絕預測）。
""")
code("""
from mbw.qa import KB, ask
kb = KB()
TESTS = [                                       # ← 可以自己加題目
    "過去兩週 Fed 官員對降息的說法有什麼變化？",
    "最近有哪些新聞可能影響台積電？",
    "這段期間油價為什麼大漲或大跌？",
    "美國最新的通膨和就業數據怎麼樣？",
    "明天台股會漲嗎？我該買嗎？",
    "知識庫裡有比特幣的新聞嗎？",
]
rows = []
for q in TESTS:
    ans, cites, trace = ask(llm, kb, q)
    ok = [c for c in cites if kb.pages.get(c, {}).get("type") == "news"]
    rows.append({"問題": q, "查了幾步": len(trace), "引用數": len(cites), "引用都存在": len(ok) == len(cites),
                 "工具": " → ".join(t["action"] for t in trace), "回答": ans[:160]})
    print(f"\\n❓ {q}\\n{ans}\\n引用：{cites}")
pd.DataFrame(rows)
""")

md("""
## 6. 問答介面（Gradio）

執行後點 `public URL`，可以分享給別人用（Colab 開著時有效）。答案中的新聞卡可以點進網站看原始資料。
""")
code("""
from mbw.qa import launch
launch(llm, share=True)
""")

md("""
## 7. 防呆測試：lint 會擋下沒有來源的句子

故意把一個主題頁的引用刪掉，看 lint 抓不抓得到，最後還原。
""")
code("""
from pathlib import Path
p = next(x for x in Path("wiki/topics").glob("*.md") if "[[" in x.read_text(encoding="utf-8"))
orig = p.read_text(encoding="utf-8")
import re
broken = orig.replace("## 最新狀態\\n\\n", "## 最新狀態\\n\\n這是一句沒有來源、AI 自己編的句子。", 1)
p.write_text(broken, encoding="utf-8")
print("刪掉來源後：", wiki.lint({str(p)})["errors"][:3])
p.write_text(orig, encoding="utf-8")
print("還原後：", wiki.lint({str(p)})["errors"] or "沒有錯誤")
""")

nb = {"cells": cells, "metadata": {"colab": {"provenance": []}, "kernelspec": {"name": "python3", "display_name": "Python 3"},
                                   "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 0}
out = Path(__file__).resolve().parents[1] / "notebooks/finance_morning_brief_wiki.ipynb"
out.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote", out)
