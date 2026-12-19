"""指令列入口。

python -m mbw.run init                       # 建立主題頁與種子公司頁
python -m mbw.run day [--date 2026-12-16]    # 跑一天（預設今天，整理昨天的新聞）
python -m mbw.run backfill --days 21         # 回補過去 21 天（已完成的日子自動跳過，可中斷後續跑）
python -m mbw.run build | lint
加上 --fake 會用假新聞＋假模型測試流程（不需要 API key、不連網）
"""
import argparse
import datetime as dt
import sys
import zoneinfo

from . import wiki
from .agent import run_day
from .config import ROOT


def today_tw():
    return dt.datetime.now(zoneinfo.ZoneInfo("Asia/Taipei")).date()


def make_llm(fake=False):
    if fake:
        from .fake import FakeLLM
        return FakeLLM()
    from .llm import LLM
    return LLM()


def backfill(days=21, until=None, llm=None, fake=False, log=print, fetch=None):
    until = until or today_tw()
    llm = llm or make_llm(fake)
    if fake and fetch is None:
        from .fake import fake_collect
        fetch = fake_collect
    results = []
    for i in range(days - 1, -1, -1):
        d = until - dt.timedelta(days=i)
        if (ROOT / "briefs" / f"{d}.md").exists():
            log(f"⏭️ {d} 已完成，跳過")
            continue
        try:
            results.append(run_day(d, llm, log=log, fetch=fetch))
        except (RuntimeError, ValueError) as e:
            log(f"⛔ {e}（已完成的日子都已保存，之後重跑會從這天接著做）")
            break
    wiki.build()
    return results


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "day", "backfill", "build", "lint", "repair"])
    ap.add_argument("--date")
    ap.add_argument("--days", type=int, default=21)
    ap.add_argument("--fake", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        wiki.init(); wiki.build(); print("已建立主題頁與公司頁")
    elif a.cmd == "repair":
        for n in wiki.repair():
            print(n)
    elif a.cmd == "build":
        print(wiki.build())
    elif a.cmd == "lint":
        r = wiki.lint()
        for e in r["errors"]:
            print("ERROR", e)
        for w in r["warnings"]:
            print("WARN ", w)
        print(r["stats"])
        sys.exit(1 if r["errors"] else 0)
    elif a.cmd == "day":
        wiki.init()
        d = dt.date.fromisoformat(a.date) if a.date else today_tw()
        fetch = None
        if a.fake:
            from .fake import fake_collect
            fetch = fake_collect
        r = run_day(d, make_llm(a.fake), fetch=fetch)
        sys.exit(0 if r["status"] != "blocked" else 1)
    elif a.cmd == "backfill":
        wiki.init()
        until = dt.date.fromisoformat(a.date) if a.date else None
        backfill(a.days, until, fake=a.fake)


if __name__ == "__main__":
    main()
