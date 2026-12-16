"""Markdown 頁面的讀寫：frontmatter、段落、slug。"""
import re
from collections import OrderedDict

FM_RE = re.compile(r"^---\n(.*?)\n---\n?", re.S)
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def parse(text):
    meta, body = OrderedDict(), text
    m = FM_RE.match(text)
    if m:
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                v = [x.strip() for x in v[1:-1].split(",") if x.strip()]
            meta[k.strip()] = v
        body = text[m.end():]
    return meta, body


def dump(meta, body):
    out = ["---"]
    for k, v in meta.items():
        if isinstance(v, (list, tuple)):
            v = "[" + ", ".join(str(x) for x in v) + "]"
        v = str(v).replace("\n", " ")
        out.append(f"{k}: {v}")
    out.append("---")
    return "\n".join(out) + "\n\n" + body.strip() + "\n"


def sections(body):
    """把內文拆成 {標題: 內容}，保留順序；'_intro' 是第一個 ## 之前的文字。"""
    secs = OrderedDict([("_intro", "")])
    cur = "_intro"
    for line in body.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            secs[cur] = ""
        else:
            secs[cur] += line + "\n"
    return OrderedDict((k, v.strip("\n")) for k, v in secs.items())


def join_sections(secs):
    parts = []
    if secs.get("_intro", "").strip():
        parts.append(secs["_intro"].strip())
    for k, v in secs.items():
        if k == "_intro":
            continue
        parts.append(f"## {k}\n\n{v.strip()}" if v.strip() else f"## {k}\n")
    return "\n\n".join(parts) + "\n"


def links(text):
    return [m.group(1).strip() for m in LINK_RE.finditer(text)]


def is_slug(s):
    return bool(s) and bool(SLUG_RE.match(s)) and len(s) <= 80
