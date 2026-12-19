# 📰 財經早報 Wiki：會自己長大的台美市場知識庫

每天早上，一個 AI Agent 會：

1. 從 Google News 收集前一天的台美財經新聞（14 組中英文關鍵字）
2. 依「對經濟的影響」與「對台股／美股的影響」打分，選出 10 則做成早報
3. **規劃**每則新聞要寫進哪些主題頁、公司頁，再逐項寫入
4. 由另一個**審查員**檢查有沒有沒來源的句子、有沒有把「預期」寫成「已發生」，最多退回 2 輪
5. 程式 **lint** 檢查，有錯誤就整天還原、不發布
6. 更新網站：早報、主題頁（最新狀態＋時間軸）、公司頁、Agent 執行紀錄

累積幾週後，就能在主題頁看到「Fed 的態度一路怎麼變」，或用問答介面問「最近有哪些新聞影響台積電」，得到有日期、有來源的回答。

- 🌐 網站：https://112305003-aa.github.io/morning-brief-wiki/
- 📓 Colab：`notebooks/finance_morning_brief_wiki.ipynb`
- 📘 規則手冊：[AGENTS.md](AGENTS.md)

## 使用的模型與技術

| 元件 | 技術 |
|---|---|
| 大型語言模型 | aisuite → Groq `openai/gpt-oss-120b`；每日額度用完自動改用 `gpt-oss-20b` → Gemini（Google AI Studio，選填）→ Groq 其他模型 |
| 新聞收集 | `feedparser` 讀 Google News RSS，用 `after:`／`before:` 日期搜尋，所以可以回補過去的日子 |
| Agent | 自己寫的流程：Tool Use（工具呼叫都有紀錄）→ Planning（先產計畫）→ Reflection（審查員退回修改） |
| 知識庫 | Markdown＋`AGENTS.md` 規則＋`mbw/wiki.py`（build、lint） |
| 問答 | 工具呼叫式 Agent（list_pages／read_page／search_news／get_brief）＋Gradio；新聞卡搜尋用 TF-IDF 字元 n-gram |
| 網站 | GitHub Pages 靜態網站（marked.js＋DOMPurify） |
| 每日自動執行 | GitHub Actions（`.github/workflows/daily.yml`，台灣時間 08:00） |

## 資料夾

```
mbw/            程式：config（來源與主題）、collect、llm、agent、wiki、qa、run
AGENTS.md       規則手冊（評分標準與寫作規則會直接放進提示詞）
raw/news/       新聞卡（只存標題、連結、AI 一句話重點）
briefs/         每日早報
wiki/topics/    總經主題頁       wiki/companies/  公司頁
runs/<日期>/    每天的候選新聞、排序、計畫、審查、工具呼叫紀錄與報告
index.html      網站          pages.json、data/  自動產生
```

## 指令

```bash
pip install -r requirements.txt
export GROQ_API_KEY=...
python -m mbw.run init                 # 建立主題頁
python -m mbw.run day                  # 跑今天
python -m mbw.run backfill --days 21   # 回補 21 天（可中斷，已完成的日子會跳過）
python -m mbw.run lint
python -m mbw.run day --fake           # 不用 API key 的離線測試（假新聞＋假模型）
python -m http.server 8000             # 本機預覽網站
```

> 只存標題、連結與 AI 撰寫的一句話重點，不存新聞全文；內容只根據標題判斷，細節以原文為準。本專案不構成投資建議。
