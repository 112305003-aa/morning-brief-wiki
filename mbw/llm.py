"""呼叫大型語言模型（aisuite → Groq）。

- 一律要求回傳 JSON，解析失敗會自動補救
- 遇到每分鐘限速（429 / TPM）依錯誤訊息建議的秒數等待後重試
- 遇到每日額度（TPD）用完，換清單中的下一個模型
"""
import json
import re
import time

from .config import FALLBACK_HINTS, MODELS


def parse_json(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()   # 推理模型的思考過程
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def groq_models():
    """向 Groq 查詢目前帳號能用的聊天模型（查不到就回傳 None）。"""
    import os
    import urllib.request
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    try:
        req = urllib.request.Request("https://api.groq.com/openai/v1/models",
                                     headers={"Authorization": f"Bearer {key}", "User-Agent": "morning-brief-wiki"})
        data = json.loads(urllib.request.urlopen(req, timeout=15).read())
        skip = ("whisper", "guard", "tts", "playai", "orpheus", "compound", "prompt-guard", "distil")
        return [m["id"] for m in data.get("data", []) if m.get("active", True) and not any(k in m["id"] for k in skip)]
    except Exception:
        return None


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"


def gemini_models():
    """Gemini（Google AI Studio）的 OpenAI 相容介面：列出可用的文字模型，依偏好排序。"""
    import os
    import urllib.request
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return []
    try:
        req = urllib.request.Request(f"{GEMINI_BASE}/models", headers={"Authorization": f"Bearer {key}"})
        ids = [m["id"].split("/")[-1] for m in json.loads(urllib.request.urlopen(req, timeout=15).read()).get("data", [])]
    except Exception:
        ids = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    skip = ("embedding", "tts", "image", "live", "audio", "aqa", "learnlm", "gemma", "imagen", "veo", "computer", "robotics")
    ids = [i for i in ids if i.startswith("gemini") and not any(k in i for k in skip)]
    order = ["flash-lite", "flash", "pro"]          # 免費額度：flash 系列最寬鬆，pro 最少
    def rank(i):
        kind = 0 if ("flash" in i and "lite" not in i) else 1 if "lite" in i else 2
        return (kind, "preview" in i or "exp" in i, -float(re.search(r"(\d+(?:\.\d+)?)", i).group(1)) if re.search(r"\d", i) else 0)
    return [f"gemini:{i}" for i in sorted(dict.fromkeys(ids), key=rank)][:4]


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, data):
        self.choices = [_Choice(data["choices"][0]["message"].get("content") or "")]
        u = data.get("usage") or {}
        self.usage = type("U", (), {"prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens")})()


def gemini_chat(model, messages, temperature=0.2, response_format=None, **_):
    import os
    import urllib.error
    import urllib.request
    body = {"model": model, "messages": messages, "temperature": temperature}
    if response_format:
        body["response_format"] = response_format
    req = urllib.request.Request(f"{GEMINI_BASE}/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {os.getenv('GEMINI_API_KEY')}",
                                          "Content-Type": "application/json"})
    try:
        return _Resp(json.loads(urllib.request.urlopen(req, timeout=180).read()))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:600]
        if e.code == 429 and ("PerDay" in detail or "per day" in detail.lower()):
            raise RuntimeError(f"429 Gemini tokens per day 額度用完：{detail}")
        raise RuntimeError(f"Error code: {e.code} - {detail}")


def pick_models(preferred=None):
    """設定的模型裡，只留 Groq 現在真的有的；再依 FALLBACK_HINTS 補上備援模型。"""
    preferred = list(preferred or MODELS)
    gem = gemini_models()
    avail = groq_models()
    if not avail:
        return preferred + [g for g in gem if g not in preferred]
    ids = [m.split(":", 1)[1] for m in preferred if m.startswith("groq:")]
    chosen = [f"groq:{i}" for i in ids if i in avail]
    chosen += [m for m in preferred if m.startswith("gemini:")]
    chosen += [g for g in gem if g not in chosen]          # Groq 的 gpt-oss 用完 → Gemini → 其他 Groq 小模型
    for hint in FALLBACK_HINTS:
        for a in avail:
            if hint in a and f"groq:{a}" not in chosen:
                chosen.append(f"groq:{a}")
    return chosen or preferred


class LLM:
    def __init__(self, models=None, reasoning_effort="low", log=print):
        try:
            import aisuite as ai
            self.client = ai.Client()
        except Exception:
            self.client = None
        self.models = pick_models(models)
        self.i = 0
        self.reasoning_effort = reasoning_effort
        self.max_tokens = {}      # 模型 → 輸出上限（遇到 OTPM 限制時自動調低）
        self.calls = []          # 每次呼叫的紀錄：任務、模型、tokens、秒數
        self.log = log

    @property
    def model(self):
        return self.models[self.i]

    def _extra(self, json_mode):
        kw = {}
        if json_mode:
            kw["response_format"] = {"type": "json_object"}
        if self.reasoning_effort and "gpt-oss" in self.model:
            kw["reasoning_effort"] = self.reasoning_effort
        elif self.reasoning_effort and "qwen3" in self.model:
            kw["reasoning_effort"] = "none"          # qwen3 的思考過程也算輸出 tokens，關掉
        if self.model in self.max_tokens:
            kw["max_tokens"] = self.max_tokens[self.model]
        return kw

    def chat(self, system, user, task="chat", json_mode=True, temperature=0.2, max_retries=8):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        use_json = json_mode
        for attempt in range(max_retries):
            t0 = time.time()
            try:
                if self.model.startswith("gemini:"):
                    resp = gemini_chat(self.model.split(":", 1)[1], messages, temperature,
                                       **({"response_format": {"type": "json_object"}} if use_json else {}))
                else:
                    resp = self.client.chat.completions.create(
                        model=self.model, messages=messages, temperature=temperature, **self._extra(use_json))
            except Exception as e:
                msg = str(e)
                if "model_not_found" in msg or "decommissioned" in msg or "does not exist" in msg:
                    if self.i + 1 < len(self.models):
                        self.log(f"   ⚠️ {self.model} 已下架或無權限，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        continue
                    raise RuntimeError("清單中沒有可用的模型了") from e
                if "tool_use_failed" in msg or "model called a tool" in msg:
                    # 模型用了原生工具呼叫格式；錯誤訊息裡有它想呼叫的內容，轉成我們的 JSON 格式
                    m = re.search(r"failed_generation['\"]?\s*:\s*['\"](.*)['\"]\s*\}\s*\}?\s*$", msg, re.S)
                    try:
                        gen = parse_json(m.group(1).encode().decode("unicode_escape") if m and "\\u" in m.group(1) else m.group(1))
                        name = gen.get("name") or gen.get("action")
                        args = gen.get("arguments") or gen.get("parameters") or gen.get("args") or {}
                        if isinstance(args, str):
                            args = parse_json(args)
                        if name:
                            self.calls.append({"task": task, "model": self.model, "seconds": 0,
                                               "prompt_tokens": None, "completion_tokens": None})
                            out = {"thought": "（模型以工具呼叫格式回覆，已自動轉換）", "action": name, "args": args}
                            return out if json_mode else json.dumps(out, ensure_ascii=False)
                    except Exception:
                        pass
                    messages = messages + [{"role": "user", "content": "請不要使用工具呼叫功能，只用純文字輸出 JSON 物件。"}]
                    continue
                if "output tokens per minute" in msg or "OTPM" in msg:
                    # 這個模型每分鐘能輸出的量很小：把輸出上限調到限制以內再試
                    m = re.search(r"Limit (\d+), Requested", msg)
                    cap = max(256, int(int(m.group(1)) * 0.9)) if m else 900
                    if self.max_tokens.get(self.model) != cap:
                        self.log(f"   ⚙️ {self.model} 每分鐘輸出上限較小，把輸出上限調為 {cap} tokens")
                        self.max_tokens[self.model] = cap
                        continue
                if "too large" in msg.lower() or "413" in msg or "reduce your message" in msg.lower():
                    # 單次請求超過這個模型的每分鐘上限，等多久都不會過 → 換下一個模型
                    if self.i + 1 < len(self.models):
                        self.log(f"   ⚠️ 輸入太長，超過 {self.model} 的上限，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        continue
                    # 已經是最後一個模型：把輸入從中間截短（保留開頭的任務說明與結尾的最新資料）再試
                    m = re.search(r"Limit (\d+), Requested (\d+)", msg)
                    ratio = min(0.85, int(m.group(1)) / int(m.group(2)) * 0.8) if m else 0.7
                    u = messages[-1]["content"]
                    if len(u) < 800:
                        raise ValueError("輸入太長，所有模型都無法處理") from e
                    keep = int(len(u) * ratio)
                    messages = messages[:-1] + [{"role": "user", "content": u[: keep // 3] + "\n……（中間省略）……\n" + u[-(keep - keep // 3):]}]
                    self.log(f"   ✂️ 輸入超過 {self.model} 的上限，截短到 {keep} 字再試")
                    continue
                if "per day" in msg or "TPD" in msg or "RPD" in msg:
                    if self.i + 1 < len(self.models):
                        self.log(f"   ⚠️ {self.model} 今日額度用完，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        continue
                    raise RuntimeError("所有模型的今日額度都用完了，請明天再繼續（進度已保存）") from e
                if "429" in msg or "rate limit" in msg.lower() or "Rate limit" in msg:
                    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", msg)
                    if m:
                        sec = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
                        wait = int(m.group(1) or 0) * 60 + sec + 1
                    else:
                        wait = 20
                    rate_hits = getattr(self, "_rate_hits", 0) + 1
                    self._rate_hits = rate_hits
                    if rate_hits >= 4 and self.i + 1 < len(self.models):   # 同一個模型連續卡住，換下一個
                        self.log(f"   ⚠️ {self.model} 連續限速，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        self._rate_hits = 0
                        continue
                    reason = re.search(r"Limit \d+, Used \d+, Requested \d+|tokens per minute|requests per minute", msg)
                    self.log(f"   ⏳ 觸發限速（{reason.group(0) if reason else msg[:80]}），等待 {wait:.0f} 秒後重試")
                    time.sleep(min(wait, 120))
                    continue
                if "reasoning_effort" in msg and self.reasoning_effort:
                    self.reasoning_effort = None      # 這個模型不支援，關掉再試
                    continue
                if use_json and ("json" in msg.lower() or "response_format" in msg):
                    use_json = False      # 模型回的 JSON 不合法時，改成一般模式再自己解析
                    continue
                if "500" in msg or "503" in msg or "UNAVAILABLE" in msg or "overloaded" in msg.lower() or "timeout" in msg.lower():
                    busy = getattr(self, "_busy_hits", 0) + 1
                    self._busy_hits = busy
                    if busy >= 3 and self.i + 1 < len(self.models):   # 這個模型一直忙線，換下一個
                        self.log(f"   ⚠️ {self.model} 暫時忙線，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        self._busy_hits = 0
                        continue
                    self.log(f"   ⏳ {self.model} 暫時忙線（{msg[:40]}），10 秒後重試")
                    time.sleep(10)
                    continue
                raise
            self._rate_hits = 0
            self._busy_hits = 0
            text = resp.choices[0].message.content
            usage = getattr(resp, "usage", None)
            self.calls.append({
                "task": task, "model": self.model, "seconds": round(time.time() - t0, 1),
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
            })
            if not json_mode:
                return text
            try:
                return parse_json(text)
            except Exception:
                if attempt + 1 < max_retries:
                    messages = messages + [{"role": "assistant", "content": text},
                                           {"role": "user", "content": "上一則不是合法 JSON，請只輸出 JSON 物件。"}]
                    continue
                raise
        raise RuntimeError(f"{task}：重試 {max_retries} 次仍失敗")
