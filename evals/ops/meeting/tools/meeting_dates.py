# -*- coding: utf-8 -*-
"""相对日期解析：把纪要里的「下周三」「本月 21 日前」「两周内」变成绝对日期。

只做评测脚本要用到的那部分表达，解析不出来的返回 None，绝不猜。
精度（precision）区分 day / decade / month，评测报告里单独统计，
因为「12 月初」和「12 月 10 日」不该被当成同一件事。
"""
from __future__ import annotations

import datetime as dt
import re

WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def _monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def _add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    day = min(d.day, _last_day(y, m + 1))
    return dt.date(y, m + 1, day)


def _last_day(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (dt.date(year, month + 1, 1) - dt.timedelta(days=1)).day


def parse(expr: str, base: dt.date) -> dict | None:
    """返回 {"date": date, "precision": "day"|"decade"|"month"} 或 None。"""
    s = expr.replace(" ", "")
    if not s:
        return None

    if s in ("今天", "今日"):
        return {"date": base, "precision": "day"}
    if s in ("明天", "明日"):
        return {"date": base + dt.timedelta(days=1), "precision": "day"}
    if s in ("后天",):
        return {"date": base + dt.timedelta(days=2), "precision": "day"}

    # 下下周三 / 下周三 / 本周五
    m = re.fullmatch(r"(下下|下|本)(?:周|星期)([一二三四五六日天])", s)
    if m:
        which, wd = m.group(1), WEEKDAY[m.group(2)]
        offset = {"本": 0, "下": 1, "下下": 2}[which] * 7
        return {"date": _monday(base) + dt.timedelta(days=offset + wd), "precision": "day"}

    # 本月 21 日前 / 下月 5 日前
    m = re.fullmatch(r"(本月|下月|下下月)(\d{1,2})日(?:前|之前)?", s)
    if m:
        target = {"本月": 0, "下月": 1, "下下月": 2}[m.group(1)]
        mm = _add_months(base, target)
        day = int(m.group(2))
        if day > _last_day(mm.year, mm.month):
            return None
        return {"date": dt.date(mm.year, mm.month, day), "precision": "day"}

    # 月底前 / 本月底前
    if s in ("月底前", "本月底前", "月底", "本月底"):
        return {"date": dt.date(base.year, base.month, _last_day(base.year, base.month)),
                "precision": "month"}

    # 两周内 / 一周内 / 三天内 / 10 天内
    m = re.fullmatch(r"(\d+|[一二两三四五六七八九十])(?:周|天|日)内", s)
    if m:
        raw = m.group(1)
        n = int(raw) if raw.isdigit() else {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
                                            "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
                                            "十": 10}[raw]
        return {"date": base + dt.timedelta(days=n * 7 if "周" in s else n), "precision": "day"}

    # 12 月初 / 12 月上旬 / 12 月中旬（不带年份，按会议年份推断，跨年时下移一年）
    m = re.fullmatch(r"(\d{1,2})月(上旬|中旬|下旬|初|中|底)", s)
    if m:
        month = int(m.group(1))
        seg = m.group(2)
        if not 1 <= month <= 12:
            return None
        year = base.year
        if month < base.month:
            year += 1
        last = _last_day(year, month)
        end = {"上旬": 10, "初": 10, "中旬": 20, "中": 20, "下旬": last, "底": last}[seg]
        return {"date": dt.date(year, month, end), "precision": "decade"}

    return None


def find_expressions(text: str) -> list[str]:
    """按出现顺序找出文本里所有日期表达（仅覆盖 parse 支持的形式）。"""
    pats = [
        r"下下(?:周|星期)[一二三四五六日天]",
        r"(?<!下)下(?:周|星期)[一二三四五六日天]",
        r"本(?:周|星期)[一二三四五六日天]",
        r"(?:本月|下月|下下月)\s*\d{1,2}\s*日(?:前|之前)?",
        r"本?月底前?",
        r"(?:\d+|[一二两三四五六七八九十])(?:周|天|日)内",
        r"\d{1,2}\s*月(?:上旬|中旬|下旬|初|中|底)",
        r"(?:今天|明天|后天)",
    ]
    hits: list[tuple[int, str]] = []
    for p in pats:
        for m in re.finditer(p, text):
            hits.append((m.start(), m.group(0)))
    hits.sort()
    return [h[1] for h in hits]
