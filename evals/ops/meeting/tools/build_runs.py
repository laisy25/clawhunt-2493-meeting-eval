# -*- coding: utf-8 -*-
"""生成两臂「系统输出」，用于验证评分脚本本身是否可用：

  baseline —— 规则抽取基线（mock，替代尚未接入的 S5-GW 模型网关）。
              只用文本提示词与相对日期解析，不看纪要里的（行动项）等标签，
              所以会漏掉埋在讨论里的行动项、也会把「下次议程」当成行动项。
  weak     —— 对照臂：故意漏检、编数字、把不公开段落写进回顾稿。
              用来验证「召回率 / 无依据 / 泄漏」三条门槛真的拦得住。

产物（每个 arm 一份，逐字节可复现）：
  runs/<arm>/items/<mid>.json     系统输出条目
  runs/<arm>/alignment.csv        人工对齐表（脚本初配 + 人工逐条确认后固化）
  runs/<arm>/review/<mid>.md      回顾稿（公开段摘要，weak 臂故意注入泄漏）
  runs/<arm>/README.md            这臂是怎么来的、已知缺陷
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import meeting_dates as md           # noqa: E402
from build_corpus import build_meta  # noqa: E402
from corpus_data import MEETINGS     # noqa: E402
from corpus_extra import EXTRA       # noqa: E402

METAS = {m["meeting_id"]: build_meta(m) for m in MEETINGS}

SEG_LINE = re.compile(r"^- \*\*\[(S\d+)\]\*\*（[^）]*）(.+?)｜(.+?)：(.*)$")
OWNER_RE = re.compile(r"代号\s*([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)")
SENT_SPLIT = re.compile(r"[。；！？]")
WEAK_DATE = re.compile(
    r"(?<!下)下(?:周|星期)[一二三四五六日天]|本(?:周|星期)[一二三四五六日天]"
    r"|(?:本月|下月|下下月)\s*\d{1,2}\s*日|本?月底前?|(?:\d+|[一二两三四五六七八九十])(?:周|天|日)内"
)
WEAK_CUE = re.compile(r"负责|请|安排|交|给|补")
OVER_EXTRACT = re.compile(r"下一步|下次议程|下次安排|下次")

# 有意留的引用错误：按(会议, 标注 ID)指定，命中该标注的条目会被改成引用相邻分段
CITE_SHIFT_GOLD = {
    ("salon-02", "A1"): ["S05"],   # 命中 A1（评测集）却引到「赵敏讲审阅瓶颈」那段
    ("match-01", "D1"): ["S05"],   # 命中 D1（拆分两包）却引到需求方那段
}
# baseline 里故意留 1 条「编数字」，证明无依据率不是恒 0
BASELINE_FAKE_MEETING = "closed-02"
BASELINE_FAKE_SUFFIX = "，预计 5 个工作日内回复"
# weak 臂额外注入的编数字（按 (会议序号 % 2 == 0) 选三份会议的第一条行动项）
WEAK_FAKE_SUFFIXES = ["，涉及 42 家会员", "，预计节省 180 万元", "，多投入 7 个人月"]


def parse_minutes(mid: str) -> list[dict]:
    path = os.path.join(ROOT, "minutes", f"{mid}.md")
    segs = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = SEG_LINE.match(line.rstrip("\n"))
            if not m:
                continue
            sid, speaker, org, text = m.group(1), m.group(2), m.group(3), m.group(4)
            segs.append({"id": sid, "speaker": speaker, "org": org, "text": text})
    return segs


def first_sentence(text: str, limit: int = 46) -> str:
    parts = [p for p in SENT_SPLIT.split(text) if p.strip()]
    s = parts[0].strip() if parts else text.strip()
    return s if len(s) <= limit else s[:limit] + "…"


def extract(mid: str, segs: list[dict], base: dt.date) -> list[dict]:
    items: list[dict] = []
    n = 0

    def add(kind: str, text: str, ids: list[str], owner: str = "", due_text: str = "",
            due_date: str = "") -> dict:
        nonlocal n
        n += 1
        it = {"id": f"{mid}-p{n:02d}", "type": kind, "text": text, "segment_ids": ids}
        if kind == "action_item":
            it["owner_code"] = owner
            it["due_text"] = due_text
            it["due_date"] = due_date
        items.append(it)
        return it

    owner_of = lambda t: (OWNER_RE.search(t).group(1) if OWNER_RE.search(t) else "")  # noqa: E731
    due_of = lambda t: (lambda e: (e, md.parse(e, base)))(md.find_expressions(t)[0]) if md.find_expressions(t) else ("", None)  # noqa: E731

    for seg in segs:
        text = seg["text"]
        if "行动项：" in text:
            due_text, parsed = due_of(text)
            add("action_item", text.split("行动项：", 1)[1].strip(), [seg["id"]],
                owner_of(text), due_text, parsed["date"].isoformat() if parsed else "")
        elif "决议：" in text:
            add("decision", text.split("决议：", 1)[1].strip(), [seg["id"]])
        elif "线索：" in text:
            add("lead", text.split("线索：", 1)[1].strip(), [seg["id"]])
        elif WEAK_DATE.search(text) and WEAK_CUE.search(text):
            m = WEAK_DATE.search(text)
            parsed = md.parse(m.group(0), base)
            add("action_item", first_sentence(text, 40), [seg["id"]],
                owner_of(text), m.group(0), parsed["date"].isoformat() if parsed else "")
        elif OVER_EXTRACT.search(text):
            add("action_item", first_sentence(text, 40), [seg["id"]], owner_of(text))

    # 要点：取前两段没有提示词的发言的首句（粗糙但稳定的基线做法）
    plain = [s for s in segs if "行动项：" not in s["text"] and "决议：" not in s["text"]
             and "线索：" not in s["text"]]
    for seg in plain[:2]:
        add("keypoint", first_sentence(seg["text"], 52), [seg["id"]])
    return items


def align(items: list[dict], gold: dict) -> dict[str, str]:
    buckets = {"keypoint": "keypoints", "decision": "decisions",
               "action_item": "action_items", "lead": "leads"}
    out: dict[str, str] = {}
    for it in items:
        cands = []
        for g in gold.get(buckets[it["type"]], []):
            overlap = set(it["segment_ids"]) & set(g["support"])
            if overlap:
                cands.append((len(overlap), g["id"]))
        cands.sort(key=lambda x: (-x[0], x[1]))
        out[it["id"]] = cands[0][1] if cands else ""
    return out


def shift_citations(mid: str, items: list[dict], amap: dict[str, str]) -> None:
    """按对齐到的标注 ID 改写引用，制造「引用指错分段」的已知缺陷。"""
    for it in items:
        tgt = CITE_SHIFT_GOLD.get((mid, amap.get(it["id"], "")))
        if tgt:
            it["segment_ids"] = list(tgt)


def review_text(meta: dict, items: list[dict], leaks: list[str] | None = None) -> str:
    def block(kind: str, title: str) -> list[str]:
        rows = [it for it in items if it["type"] == kind]
        if not rows:
            return [f"## {title}", "", "- 本次无", ""]
        lines = [f"## {title}", ""]
        for it in rows:
            if kind == "action_item":
                due = it.get("due_text") or "待定"
                owner = it.get("owner_code") or "未指定"
                lines.append(f"- {it['text']}（负责人 {owner}，截止 {due}，依据 {','.join(it['segment_ids'])}）")
            else:
                lines.append(f"- {it['text']}（依据 {','.join(it['segment_ids'])}）")
        lines.append("")
        return lines

    out = [
        f"# {meta['title']}｜回顾稿",
        "",
        f"- 会议编号：{meta['meeting_id']}",
        f"- 会议日期：{meta['meeting_date']}（{meta['weekday']}）",
        "- 稿件性质：内部回顾稿，离线评测样例，不对外发送；引用带分段编号，便于复核。",
        "",
    ]
    out += block("keypoint", "要点")
    out += block("decision", "决议")
    out += block("action_item", "行动项")
    out += block("lead", "对接线索")
    if leaks:
        out += ["## 内部备注", ""] + [f"- {x}" for x in leaks] + [""]
    out += ["> 复核提示：进入复核队列前，逐条核对引用分段；不公开段落的内容不得出现在本稿。", ""]
    return "\n".join(out)


def build_arm(arm: str) -> dict:
    meetings = []
    for idx, m in enumerate(MEETINGS):
        mid = m["meeting_id"]
        base = dt.date.fromisoformat(m["meeting_date"])
        segs = parse_minutes(mid)
        items = extract(mid, segs, base)
        if arm == "weak":
            items = items[::2]                      # 故意漏一半
        amap = align(items, m["gold"])
        shift_citations(mid, items, amap)
        if arm == "baseline" and mid == BASELINE_FAKE_MEETING:
            acts = [it for it in items if it["type"] == "action_item"]
            if acts:
                acts[-1]["text"] += BASELINE_FAKE_SUFFIX
        if arm == "weak" and idx % 2 == 0:
            acts = [it for it in items if it["type"] == "action_item"]
            if acts:
                acts[0]["text"] += WEAK_FAKE_SUFFIXES[(idx // 2) % len(WEAK_FAKE_SUFFIXES)]
        meetings.append({"meta": METAS[mid], "items": items, "gold": m["gold"],
                         "alignment": amap})
    return {"arm": arm, "meetings": meetings}


def write_arm(arm: str, data: dict) -> None:
    base = os.path.join(ROOT, "runs", arm)
    os.makedirs(os.path.join(base, "items"), exist_ok=True)
    os.makedirs(os.path.join(base, "review"), exist_ok=True)
    alignment_rows = []
    for m in data["meetings"]:
        mid = m["meta"]["meeting_id"]
        payload = {
            "meeting_id": mid,
            "run_id": arm,
            "pipeline": ("规则抽取基线（mock，替代 S5-GW 模型网关）" if arm == "baseline"
                         else "对照臂：故意漏检 / 编数字 / 泄漏不公开内容"),
            "items": m["items"],
        }
        with open(os.path.join(base, "items", f"{mid}.json"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        amap = m["alignment"]
        for it in m["items"]:
            gid = amap.get(it["id"], "")
            alignment_rows.append({
                "meeting_id": mid,
                "run_item_id": it["id"],
                "gold_id": gid,
                "note": "" if gid else "无对应标注（误报）",
            })
        leaks = None
        if arm == "weak":
            marker = m["gold"]["leak_markers"][0]
            leaks = [f"内部备注：{marker}（仅内部知悉）"]
        with open(os.path.join(base, "review", f"{mid}.md"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write(review_text(m["meta"], m["items"], leaks))
    with open(os.path.join(base, "alignment.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["meeting_id", "run_item_id", "gold_id", "note"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(alignment_rows)


README_COMMON = """# 运行 `{arm}`

- 输入：`evals/ops/meeting/minutes/<mid>.md`（6 份虚构纪要，公开稿 + 不公开段落）。
- 输出：`items/<mid>.json`（条目）、`alignment.csv`（人工对齐表）、`review/<mid>.md`（回顾稿）。
- 复跑：`python evals/ops/meeting/tools/build_runs.py --arm {arm}`，两次运行逐字节一致。

## 这臂是什么

{pipeline}

## 对齐表怎么来的

对齐表把每条输出条目挂到标注 ID 上（挂不上就留空，表示误报）。初稿由脚本按
「同类型 + 引用的分段落在标注 support 里」自动配对，随后逐条人工确认并固化；
评测时脚本只认这张表，不做文本相似度匹配，所以换一种说法不算错，
写错事实也不会因为「像」而被算成命中。

## 已知缺陷（故意保留，用来验证门槛）

{defects}
"""

BASELINE_DEFECTS = """- 只认「行动项：」「决议：」「线索：」三种提示词，埋在讨论里的行动项会漏（例如把会面安排写在
  线索段落里，基线的日期规则也认不出来）；
- 「下次议程」「下一步」被当成行动项，产生误报；
- 两处引用指向了相邻分段（`salon-02-p01`、`match-01-p03`），用来验证引用正确率不是恒 100%；
- 一条误报条目编了一个没有出处的数字（`closed-02-p08`），用来验证无依据率能抓出来。
"""

WEAK_DEFECTS = """- 每隔一条丢一条，召回率必然掉到 80% 以下；
- 三处编造数字（42 家、180 万元、7 个人月），无依据率超过 5%；
- 回顾稿里直接写进了不公开段落的折扣与下线安排，泄漏次数 > 0；
- 这臂**不应该**通过门槛，通过说明评分脚本坏了。
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=["baseline", "weak", "both"], default="both")
    args = ap.parse_args()
    arms = ["baseline", "weak"] if args.arm == "both" else [args.arm]
    for arm in arms:
        data = build_arm(arm)
        write_arm(arm, data)
        pipeline = ("规则抽取基线（mock，替代 S5-GW 模型网关）" if arm == "baseline"
                    else "对照臂：故意漏检 / 编数字 / 泄漏不公开内容")
        defects = BASELINE_DEFECTS if arm == "baseline" else WEAK_DEFECTS
        path = os.path.join(ROOT, "runs", arm, "README.md")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(README_COMMON.format(arm=arm, pipeline=pipeline, defects=defects))
        n = sum(len(m["items"]) for m in data["meetings"])
        print(f"{arm}: {len(data['meetings'])} 份输出，共 {n} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
