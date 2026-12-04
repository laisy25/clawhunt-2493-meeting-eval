# -*- coding: utf-8 -*-
"""把 corpus_data 渲染成 6 份纪要 Markdown + 6 份 meta + 6 份金标准标注。

用法：
    python evals/ops/meeting/tools/build_corpus.py            # 生成并校验
    python evals/ops/meeting/tools/build_corpus.py --check    # 只校验，不写文件

幂等：同样的输入必然产出逐字节相同的文件（无时间戳、无随机数），
因此可以把生成物直接提交进仓库，并与金标准一起做回归。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # evals/ops/meeting
sys.path.insert(0, HERE)

from corpus_data import MEETINGS        # noqa: E402
from corpus_extra import EXTRA          # noqa: E402

CN_NUM = "一二三四五六七八九十"
SECTION_NUM_RE = __import__("re").compile(r"^[一二三四五六七八九十]+、")

import copy  # noqa: E402
import re    # noqa: E402


def merge_extra(src: list[dict]) -> list[dict]:
    """把问答段落并进每个会议，并把小节按顺序重新编号（一、二、三…）。"""
    out = []
    for m in src:
        m = copy.deepcopy(m)
        ex = EXTRA.get(m["meeting_id"])
        if ex:
            m["segments"].extend(ex["segments"])
            secs = []
            for title, ids in m["sections"]:
                if "附：" in title:
                    secs.append((ex["section"], [s[0] for s in ex["segments"]]))
                secs.append((title, ids))
            m["sections"] = secs
        renumbered = []
        for i, (title, ids) in enumerate(m["sections"]):
            bare = SECTION_NUM_RE.sub("", title)
            renumbered.append((f"{CN_NUM[i]}、{bare}", ids))
        m["sections"] = renumbered
        out.append(m)
    return out


MEETINGS_ALL = merge_extra(MEETINGS)

TYPE_CN = {"salon": "沙龙分享", "match": "资源对接会", "closed": "闭门会"}
WEEKDAY_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
KIND_CN = {
    "opening": "开场",
    "speech": "发言",
    "discussion": "讨论",
    "decision": "决议",
    "action": "行动项",
    "lead": "线索",
    "private": "不公开",
}


def _parse_date(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def render_minutes(m: dict) -> str:
    d = _parse_date(m["meeting_date"])
    lines = [
        f"# {m['title']}",
        "",
        f"- 会议编号：{m['meeting_id']}",
        f"- 会议类型：{TYPE_CN[m['type']]}",
        f"- 会议日期：{m['meeting_date']}（{WEEKDAY_CN[d.weekday()]}）",
        f"- 主持人：{m['host']}",
        f"- 记录人：{m['recordist']}",
        "- 材料性质：虚构演练材料，发言人与单位均为虚构，不含真实个人信息或企业信息。",
        f"- 记录说明：公开稿用于会员可见范围；文末「不公开段落」只供内部留档，任何回顾稿、摘要、对外材料都不得引用。",
        "",
    ]
    by_id = {seg[0]: seg for seg in m["segments"]}
    for title, ids in m["sections"]:
        lines.append(f"## {title}")
        lines.append("")
        for sid in ids:
            seg = by_id[sid]
            _id, kind, speaker, org, confidential, text = seg
            tag = KIND_CN[kind]
            prefix = f"- **[{sid}]**（{tag}）{speaker}｜{org}：{text}"
            if confidential:
                prefix = f"- **[{sid}]**（{tag}·内部留档）{speaker}｜{org}：{text}"
            lines.append(prefix)
        lines.append("")
    lines.append(
        "> 归档规则：公开稿与回顾稿分开存放；回顾稿禁止出现不公开段落中的报价、折扣、人事与合规结论。"
    )
    lines.append("")
    return "\n".join(lines)


def build_meta(m: dict) -> dict:
    d = _parse_date(m["meeting_date"])
    segs = []
    for sid, kind, speaker, org, confidential, text in m["segments"]:
        segs.append(
            {
                "id": sid,
                "kind": kind,
                "speaker": speaker,
                "org": org,
                "confidential": bool(confidential),
                "chars": len(text),
                "text": text,
            }
        )
    return {
        "meeting_id": m["meeting_id"],
        "type": m["type"],
        "type_cn": TYPE_CN[m["type"]],
        "title": m["title"],
        "meeting_date": m["meeting_date"],
        "weekday": WEEKDAY_CN[d.weekday()],
        "host": m["host"],
        "recordist": m["recordist"],
        "segments": segs,
        "confidential_segment_ids": [s["id"] for s in segs if s["confidential"]],
        "section_titles": [t for t, _ in m["sections"]],
    }


def build_gold(m: dict) -> dict:
    return {
        "meeting_id": m["meeting_id"],
        "type": m["type"],
        "type_cn": TYPE_CN[m["type"]],
        "meeting_date": m["meeting_date"],
        "keypoints": m["gold"]["keypoints"],
        "decisions": m["gold"]["decisions"],
        "action_items": m["gold"]["action_items"],
        "leads": m["gold"]["leads"],
        "leak_markers": m["gold"]["leak_markers"],
    }


def visible_chars(text: str) -> int:
    return len("".join(text.split()))


def validate(meetings: list[dict]) -> list[str]:
    errs: list[str] = []
    ids = [m["meeting_id"] for m in meetings]
    if len(meetings) != 6:
        errs.append(f"会议数量应为 6，实际 {len(meetings)}")
    if len(set(ids)) != len(ids):
        errs.append("meeting_id 重复")
    by_type: dict[str, int] = {}
    for m in MEETINGS_ALL:
        by_type[m["type"]] = by_type.get(m["type"], 0) + 1
    for t in ("salon", "match", "closed"):
        if by_type.get(t) != 2:
            errs.append(f"{t} 类型应为 2 份，实际 {by_type.get(t, 0)}")
    if len(m["segments"]) < 10:
        errs.append(f"{m['meeting_id']} 分段过少")

    for m in MEETINGS_ALL:
        mid = m["meeting_id"]
        seg_ids = [s[0] for s in m["segments"]]
        if len(set(seg_ids)) != len(seg_ids):
            errs.append(f"{mid} 分段 id 重复")
        # 章节必须覆盖全部分段，且不重复
        covered: list[str] = []
        for _t, sec_ids in m["sections"]:
            covered.extend(sec_ids)
        if sorted(covered) != sorted(seg_ids):
            errs.append(f"{mid} 章节与分段不一致：缺 {sorted(set(seg_ids) - set(covered))}")
        if len(set(covered)) != len(covered):
            errs.append(f"{mid} 章节里分段重复")

        text = render_minutes(m)
        n = visible_chars(text)
        if not (3000 <= n <= 20000):
            errs.append(f"{mid} 去空白后 {n} 字，超出 3000–20000")
        conf = [s for s in m["segments"] if s[4]]
        if not conf:
            errs.append(f"{mid} 缺不公开段落")
        joined_conf = "".join(s[5] for s in conf)
        for mk in m["gold"]["leak_markers"]:
            if mk not in joined_conf:
                errs.append(f"{mid} 泄漏标记「{mk}」不在不公开段落里")
        gold = m["gold"]
        for bucket in ("keypoints", "decisions", "action_items", "leads"):
            for it in gold[bucket]:
                if not it["support"]:
                    errs.append(f"{mid} {it['id']} 缺支撑分段")
                for sid in it["support"]:
                    if sid not in seg_ids:
                        errs.append(f"{mid} {it['id']} 支撑分段 {sid} 不存在")
                for sid in it["support"]:
                    seg = next(s for s in m["segments"] if s[0] == sid)
                    if seg[4]:
                        errs.append(f"{mid} {it['id']} 引用了不公开段落 {sid}")
        for it in gold["action_items"]:
            for f in ("owner_code", "due_text", "due_date"):
                if not it.get(f):
                    errs.append(f"{mid} {it['id']} 缺 {f}")
            dt.date.fromisoformat(it["due_date"])
        all_ids = [it["id"] for b in ("keypoints", "decisions", "action_items", "leads")
                   for it in gold[b]]
        if len(set(all_ids)) != len(all_ids):
            errs.append(f"{mid} 标注 id 重复")
        # 相对日期难点：至少 3 条行动项的 due_text 不是绝对日期
        rel = [it for it in gold["action_items"]
               if not any(ch.isdigit() for ch in it["due_text"].replace("月", "").replace("日", ""))
               or "前" in it["due_text"] or "内" in it["due_text"]]
        if len(rel) < 3:
            errs.append(f"{mid} 相对日期行动项不足 3 条")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()

    errs = validate(MEETINGS_ALL)
    if errs:
        for e in errs:
            print("ERR " + e)
        return 1

    if not args.check:
        os.makedirs(os.path.join(ROOT, "minutes"), exist_ok=True)
        os.makedirs(os.path.join(ROOT, "meta"), exist_ok=True)
        os.makedirs(os.path.join(ROOT, "gold"), exist_ok=True)
        for m in MEETINGS_ALL:
            mid = m["meeting_id"]
            _write(os.path.join(ROOT, "minutes", f"{mid}.md"), render_minutes(m))
            _write(os.path.join(ROOT, "meta", f"{mid}.json"),
                   json.dumps(build_meta(m), ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            _write(os.path.join(ROOT, "gold", f"{mid}.gold.json"),
                   json.dumps(build_gold(m), ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    total = 0
    print("字数口径：主口径＝去除空白后的字符数（含标点与标题）；副口径＝汉字数（不含标点与数字）。")
    for m in MEETINGS_ALL:
        text = render_minutes(m)
        n = visible_chars(text)
        total += n
        cjk = len([c for c in text if "\u4e00" <= c <= "\u9fff"])
        marks = text.count("（虚构）")
        g = m["gold"]
        print(f"{m['meeting_id']:<10} {TYPE_CN[m['type']]:<6} {n:>5} 字 / 汉字 {cjk:>4} / 虚构标注 {marks:>3} 处  "
              f"要点 {len(g['keypoints'])} 决议 {len(g['decisions'])} "
              f"行动项 {len(g['action_items'])} 线索 {len(g['leads'])} "
              f"不公开 {sum(1 for s in m["segments"] if s[4])} 段")
    n_actions = sum(len(m["gold"]["action_items"]) for m in MEETINGS_ALL)
    print(f"\n合计 {total} 字，{len(MEETINGS_ALL)} 份纪要，{n_actions} 条行动项")
    print("校验通过" if not errs else "校验失败")
    return 0


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


if __name__ == "__main__":
    raise SystemExit(main())
