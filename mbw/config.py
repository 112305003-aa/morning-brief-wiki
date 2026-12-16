"""設定：模型、新聞查詢、主題清單。要修改來源或主題，改這個檔案就好。"""
import os
from pathlib import Path

ROOT = Path(os.getenv("MBW_ROOT", Path(__file__).resolve().parents[1]))

# 模型：依序嘗試，前一個的每日額度（TPD）用完就換下一個
MODELS = [m.strip() for m in os.getenv(
    "MBW_MODELS", "groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b,groq:llama-3.3-70b-versatile").split(",") if m.strip()]

# 網站網址（問答介面把 [[slug]] 轉成可點的連結用）
SITE_URL = os.getenv("MBW_SITE_URL", "https://112305003-aa.github.io/morning-brief-wiki/")

# Google News RSS：(語言版本, 關鍵字)
EDITIONS = {
    "zh": "hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
    "en": "hl=en-US&gl=US&ceid=US:en",
}
QUERIES = [
    ("zh", "台股 OR 加權指數"),
    ("zh", "台積電"),
    ("zh", "央行 利率 OR 新台幣"),
    ("zh", "外資 買賣超"),
    ("zh", "美股 OR 費半"),
    ("zh", "聯準會 OR 降息"),
    ("en", "Federal Reserve"),
    ("en", "inflation CPI"),
    ("en", "jobs report payrolls"),
    ("en", "oil prices"),
    ("en", "Nvidia OR semiconductor stocks"),
    ("en", "tariffs trade"),
    ("en", "Treasury yields"),
    ("en", "Wall Street stocks"),
]
PER_QUERY = int(os.getenv("MBW_PER_QUERY", "6"))
TOP_N = 10

# 固定的總經主題頁（slug: (標題, 一句話說明)）
TOPICS = {
    "fed-rates": ("聯準會與美國利率", "FOMC 決策、官員談話、降息／升息預期"),
    "us-inflation": ("美國通膨", "CPI、PCE、PPI 與物價預期"),
    "us-jobs": ("美國就業", "非農就業、失業率、初領失業金"),
    "treasury-yields": ("美債殖利率", "10 年期與 2 年期殖利率、債市動向"),
    "us-stocks": ("美股大盤", "道瓊、標普 500、那斯達克、費半"),
    "taiwan-stocks": ("台股大盤", "加權指數、外資買賣超、成交量"),
    "tw-central-bank": ("台灣央行與新台幣", "央行利率、匯率、選擇性信用管制"),
    "semiconductors-ai": ("半導體與 AI", "晶片供應鏈、AI 需求、出口管制"),
    "tariffs-trade": ("關稅與貿易", "美國關稅政策、貿易協議、出口數據"),
    "oil-energy": ("油價與能源", "原油、OPEC+、天然氣"),
    "geopolitics": ("地緣政治與戰爭", "戰爭、制裁、兩岸與國際衝突"),
    "china-economy": ("中國經濟", "中國數據、刺激政策、人民幣"),
}

# 一開始就建立的公司頁；其他公司由 Agent 視新聞新增
SEED_COMPANIES = {
    "tsmc": "台積電",
    "nvidia": "NVIDIA",
}
