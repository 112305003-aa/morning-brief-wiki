"""呼叫大型語言模型（aisuite → Groq）。

- 一律要求回傳 JSON，解析失敗會自動補救
- 遇到每分鐘限速（429 / TPM）依錯誤訊息建議的秒數等待後重試
- 遇到每日額度（TPD）用完，換清單中的下一個模型
"""
import json
import re
import time

from .config import MODELS


def parse_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


class LLM:
    def __init__(self, models=None, reasoning_effort="low", log=print):
        import aisuite as ai
        self.client = ai.Client()
        self.models = list(models or MODELS)
        self.i = 0
        self.reasoning_effort = reasoning_effort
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
        return kw

    def chat(self, system, user, task="chat", json_mode=True, temperature=0.2, max_retries=8):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        use_json = json_mode
        for attempt in range(max_retries):
            t0 = time.time()
            try:
                resp = self.client.chat.completions.create(
                    model=self.model, messages=messages, temperature=temperature, **self._extra(use_json))
            except Exception as e:
                msg = str(e)
                if "per day" in msg or "TPD" in msg or "RPD" in msg:
                    if self.i + 1 < len(self.models):
                        self.log(f"   ⚠️ {self.model} 今日額度用完，改用 {self.models[self.i + 1]}")
                        self.i += 1
                        continue
                    raise RuntimeError("所有模型的今日額度都用完了，請明天再繼續（進度已保存）") from e
                if "429" in msg or "rate limit" in msg.lower() or "Rate limit" in msg:
                    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", msg)
                    wait = (int(m.group(1) or 0) * 60 + float(m.group(2)) + 1) if m else 15
                    self.log(f"   ⏳ 觸發限速，等待 {wait:.0f} 秒後重試")
                    time.sleep(min(wait, 120))
                    continue
                if "reasoning_effort" in msg and self.reasoning_effort:
                    self.reasoning_effort = None      # 這個模型不支援，關掉再試
                    continue
                if use_json and ("json" in msg.lower() or "response_format" in msg):
                    use_json = False      # 模型回的 JSON 不合法時，改成一般模式再自己解析
                    continue
                if attempt < 2 and ("500" in msg or "503" in msg or "timeout" in msg.lower()):
                    time.sleep(5)
                    continue
                raise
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
