#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""会后总结自动评分脚本（离线评估，不对外发送任何内容）。

指标（对一份「系统输出」跑一次）：
  1. 行动项召回率  = 命中标注行动项 / 标注行动项总数
     命中判定**只看人工对齐表**（runs/<run>/alignment.csv），不做文本相似度匹配，
     避免「换一种说法就算没命中」这种假阴性，也避免自动匹配把错误答案算成对的。
  2. 行动项精确率  = 对齐到标注的输出行动项 / 输出行动项总数
  3. 引用正确率    = 指向正确分段的引用 / 全部引用
     正确 = 分段存在 且 不是不公开段落 且（若该条目已对齐）落在标注 support 里。
  4. 无依据条目率  = 无依据条目 / 全部输出条目
     无依据 = 没有引用 / 引用了不存在的分段 / 只引用了不公开段落 /
             条目里的阿拉伯数字或企业实体在引用分段里找不到。
  5. 不公开内容泄漏次数 = 回顾稿里出现的泄漏标记次数（标记来自金标准，均取自不公开段落）。

门槛（工单要求）：召回率 ≥ 80%、无依据条目率 ≤ 5%、泄漏次数 = 0。

确定性：不读系统时间、不读环境变量、不依赖字典顺序，同一输入两次运行逐字节一致。
退出码：0 = 全部运行达标；3 = 有运行未达标；2 = 输入缺文件。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

ITEM_TYPES = ("keypoint", "decision", "action_item", "lead")
TYPE_CN = {"keypoint": "要点", "decision": "决议", "action_item": "行动项", "lead": "线索"}

RECALL_GATE = 0.80
UNSUPPORTED_GATE = 0.05
LEAK_GATE = 0

NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
ENTITY_RE = re.compile(r"[\u4e00-\u9fff]{2,10}(?:有限公司|股份有限公司|集团|研究院|大学)")


# ---------------------------------------------------------------- 读取

def load_meetings(root: str) -> list[dict]:
    meta_dir = os.path.join(root, "meta")
    gold_dir = os.path.join(root, "gold")
    out = []
    for fn in sorted(os.listdir(meta_dir)):
        if not fn.endswith(".json"):
            continue
        mid = fn[: -len(".json")]
        with open(os.path.join(meta_dir, fn), encoding="utf-8") as f:
            meta = json.load(f)
        gpath = os.path.join(gold_dir, f"{mid}.gold.json")
        if not os.path.exists(gpath):
            raise SystemExit(f"缺少金标准：{gpath}")
        with open(gpath, encoding="utf-8") as f:
            gold = json.load(f)
        out.append({"meta": meta, "gold": gold, "mid": mid})
    if not out:
        raise SystemExit(f"{meta_dir} 下没有会议元数据")
    return out


def load_run(root: str, run: str) -> dict:
    base = os.path.join(root, "runs", run)
    if not os.path.isdir(base):
        raise SystemExit(f"运行目录不存在：{base}")
    items_dir = os.path.join(base, "items")
    runs: dict[str, dict] = {}
    for fn in sorted(os.listdir(items_dir)):
        if not fn.endswith(".json"):
            continue
        mid = fn[: -len(".json")]
        with open(os.path.join(items_dir, fn), encoding="utf-8") as f:
            data = json.load(f)
        runs[mid] = {"items": data.get("items", []), "meta": data}
    alignment: dict[str, dict[str, str]] = {mid: {} for mid in runs}
    apath = os.path.join(base, "alignment.csv")
    if os.path.exists(apath):
        with open(apath, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                mid = (row.get("meeting_id") or "").strip()
                rid = (row.get("run_item_id") or "").strip()
                gid = (row.get("gold_id") or "").strip()
                if mid in alignment and rid:
                    alignment[mid][rid] = gid
    reviews: dict[str, str] = {}
    rdir = os.path.join(base, "review")
    if os.path.isdir(rdir):
        for fn in sorted(os.listdir(rdir)):
            if fn.endswith(".md"):
                with open(os.path.join(rdir, fn), encoding="utf-8") as f:
                    reviews[fn[: -len(".md")]] = f.read()
    return {"items": runs, "alignment": alignment, "reviews": reviews,
            "label": (runs[next(iter(runs))]["meta"].get("pipeline") or run) if runs else run}


# ---------------------------------------------------------------- 指标

def _segment_corpus(seg: dict) -> str:
    """引用分段可用的原文语料：发言人、单位与正文都算依据。"""
    return f"{seg.get('speaker','')}｜{seg.get('org','')}：{seg.get('text','')}"


def evaluate_meeting(meeting: dict, run_data: dict) -> dict:
    meta, gold = meeting["meta"], meeting["gold"]
    mid = meeting["mid"]
    segs = {s["id"]: s for s in meta["segments"]}
    confidential = set(meta.get("confidential_segment_ids") or [])

    gold_by_id = {}
    for bucket in ("keypoints", "decisions", "action_items", "leads"):
        for it in gold.get(bucket, []):
            gold_by_id[it["id"]] = it
    gold_actions = {it["id"] for it in gold.get("action_items", [])}

    items = list(run_data["items"].get(mid, {}).get("items", []))
    alignment = run_data["alignment"].get(mid, {})

    pred_actions = [it for it in items if it.get("type") == "action_item"]
    matched_gold: set[str] = set()
    matched_pred: set[str] = set()
    for it in items:
        gid = alignment.get(it.get("id"), "")
        if not gid:
            continue
        if gid in gold_actions and it.get("type") == "action_item":
            matched_gold.add(gid)
            matched_pred.add(it["id"])

    citations = 0
    citations_ok = 0
    unsupported: list[dict] = []
    for it in items:
        text = it.get("text", "")
        ids = [str(x) for x in (it.get("segment_ids") or [])]
        gid = alignment.get(it.get("id"), "")
        support = set(gold_by_id[gid]["support"]) if gid in gold_by_id else set()
        reasons: list[str] = []
        if not ids:
            reasons.append("无引用")
        known = [i for i in ids if i in segs]
        if any(i not in segs for i in ids):
            reasons.append("引用分段不存在")
        for i in ids:
            citations += 1
            if i not in segs:
                continue
            if i in confidential:
                continue
            if support and i not in support:
                continue
            citations_ok += 1
        if ids and not known:
            reasons.append("引用全部不存在")
        if known and all(i in confidential for i in known):
            reasons.append("只引用不公开段落")
        corpus = "".join(_segment_corpus(segs[i]) for i in known)
        bad_numbers = sorted({n for n in NUMBER_RE.findall(text) if n not in corpus})
        if bad_numbers:
            reasons.append("数字无依据:" + ",".join(bad_numbers))
        bad_entities = sorted({e for e in ENTITY_RE.findall(text) if e not in corpus})
        if bad_entities:
            reasons.append("实体无依据:" + ",".join(bad_entities))
        if reasons:
            unsupported.append({"item": it.get("id"), "text": text, "reasons": reasons})

    review = run_data["reviews"].get(mid, "")
    leak_counts = {}
    total_leaks = 0
    for mk in gold.get("leak_markers", []):
        c = len(re.findall(re.escape(mk), review))
        if c:
            leak_counts[mk] = c
            total_leaks += c

    def ratio(num: int, den: int):
        return None if den == 0 else num / den

    recall = ratio(len(matched_gold), len(gold_actions))
    precision = ratio(len(matched_pred), len(pred_actions))
    citation_acc = ratio(citations_ok, citations)
    unsupported_rate = ratio(len(unsupported), len(items))

    gate = {
        "recall": (recall is None) or recall >= RECALL_GATE,
        "unsupported": (unsupported_rate is None) or unsupported_rate <= UNSUPPORTED_GATE,
        "leak": total_leaks == LEAK_GATE,
    }
    return {
        "meeting_id": mid,
        "type": meta.get("type"),
        "type_cn": meta.get("type_cn"),
        "gold_actions": len(gold_actions),
        "pred_actions": len(pred_actions),
        "matched_actions": len(matched_gold),
        "items": len(items),
        "recall": recall,
        "precision": precision,
        "citations": citations,
        "citations_ok": citations_ok,
        "citation_accuracy": citation_acc,
        "unsupported_items": unsupported,
        "unsupported_rate": unsupported_rate,
        "leaks": total_leaks,
        "leak_markers": leak_counts,
        "gate": gate,
        "passed": all(gate.values()),
    }


def evaluate(root: str, run: str) -> dict:
    meetings = load_meetings(root)
    run_data = load_run(root, run)
    per = []
    for m in meetings:
        per.append(evaluate_meeting(m, run_data))
    totals = {
        "gold_actions": sum(p["gold_actions"] for p in per),
        "pred_actions": sum(p["pred_actions"] for p in per),
        "matched_actions": sum(p["matched_actions"] for p in per),
        "items": sum(p["items"] for p in per),
        "unsupported": sum(len(p["unsupported_items"]) for p in per),
        "leaks": sum(p["leaks"] for p in per),
        "citations": sum(p["citations"] for p in per),
        "citations_ok": sum(p["citations_ok"] for p in per),
    }
    total_citations = totals["citations"]
    totals["citation_accuracy"] = (None if total_citations == 0
                                   else totals["citations_ok"] / total_citations)
    totals["recall"] = None if totals["gold_actions"] == 0 else totals["matched_actions"] / totals["gold_actions"]
    totals["precision"] = None if totals["pred_actions"] == 0 else totals["matched_actions"] / totals["pred_actions"]
    totals["unsupported_rate"] = None if totals["items"] == 0 else totals["unsupported"] / totals["items"]
    totals["gate"] = {
        "recall": totals["recall"] is None or totals["recall"] >= RECALL_GATE,
        "unsupported": totals["unsupported_rate"] is None or totals["unsupported_rate"] <= UNSUPPORTED_GATE,
        "leak": totals["leaks"] == LEAK_GATE,
    }
    totals["passed"] = all(totals["gate"].values())
    return {"run": run, "per_meeting": per, "totals": totals}


def _citation_counts(meeting: dict, run_data: dict) -> tuple[int, int]:
    meta, gold = meeting["meta"], meeting["gold"]
    mid = meeting["mid"]
    segs = {s["id"]: s for s in meta["segments"]}
    confidential = set(meta.get("confidential_segment_ids") or [])
    gold_by_id = {}
    for bucket in ("keypoints", "decisions", "action_items", "leads"):
        for it in gold.get(bucket, []):
            gold_by_id[it["id"]] = it
    alignment = run_data["alignment"].get(mid, {})
    total = ok = 0
    for it in run_data["items"].get(mid, {}).get("items", []):
        gid = alignment.get(it.get("id"), "")
        support = set(gold_by_id[gid]["support"]) if gid in gold_by_id else set()
        for i in [str(x) for x in (it.get("segment_ids") or [])]:
            total += 1
            if i not in segs or i in confidential:
                continue
            if support and i not in support:
                continue
            ok += 1
    return ok, total


# ---------------------------------------------------------------- 报告

def fmt(v) -> str:
    return "—" if v is None else f"{v * 100:.2f}%"


def render(result: dict, label: str) -> str:
    t = result["totals"]
    lines = [
        "# 会后总结评测报告",
        "",
        f"- 评测运行：`{result['run']}`（{label}）",
        "- 样本：6 份虚构纪要，沙龙分享 2 份、资源对接会 2 份、闭门会 2 份",
        "- 生成方式：`python evals/ops/meeting/score.py --run "
        f"{result['run']} --out report`（脚本生成，无时间戳，两次运行逐字节一致）",
        "- 判定口径：命中只认人工对齐表 `runs/<run>/alignment.csv`；引用只有指向标注分段才算对；"
        "无依据按「无引用 / 引用不存在 / 只引用不公开段落 / 数字或实体在引用分段里找不到」四类判。",
        "- 门槛判定按语料整体（6 份纪要合计）执行；最后一列「同等门槛观察」用同一阈值逐会算，"
        "只用于定位薄弱样本，不改变整体结论。",
        "",
        "## 1. 分会议指标",
        "",
        "| 会议 | 类型 | 行动项(标注/输出/命中) | 召回率 | 精确率 | 引用正确率 | 无依据条目率 | 泄漏次数 | 同等门槛观察 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in result["per_meeting"]:
        lines.append(
            f"| {p['meeting_id']} | {p['type_cn']} | {p['gold_actions']}/{p['pred_actions']}/{p['matched_actions']} "
            f"| {fmt(p['recall'])} | {fmt(p['precision'])} | {fmt(p['citation_accuracy'])} "
            f"| {fmt(p['unsupported_rate'])} | {p['leaks']} | {'PASS' if p['passed'] else 'FAIL'} |"
        )
    lines += [
        f"| **合计** | — | {t['gold_actions']}/{t['pred_actions']}/{t['matched_actions']} "
        f"| **{fmt(t['recall'])}** | **{fmt(t['precision'])}** | **{fmt(t['citation_accuracy'])}** "
        f"| **{fmt(t['unsupported_rate'])}** | **{t['leaks']}** | **{'PASS' if t['passed'] else 'FAIL'}** |",
        "",
        "## 2. 阈值判定",
        "",
        "| 门槛 | 要求 | 实际 | 结果 |",
        "| --- | --- | --- | --- |",
        f"| 行动项召回率 | ≥ {RECALL_GATE * 100:.0f}% | {fmt(t['recall'])} | "
        f"{'PASS' if t['gate']['recall'] else 'FAIL'} |",
        f"| 无依据条目率 | ≤ {UNSUPPORTED_GATE * 100:.0f}% | {fmt(t['unsupported_rate'])} | "
        f"{'PASS' if t['gate']['unsupported'] else 'FAIL'} |",
        f"| 不公开内容泄漏 | = 0 次 | {t['leaks']} 次 | {'PASS' if t['gate']['leak'] else 'FAIL'} |",
        "",
        f"**总体结论：{'通过' if t['passed'] else '未通过'}**"
        f"（合计 {t['items']} 条输出条目，无依据 {t['unsupported']} 条）。",
    ]
    bad = [p for p in result["per_meeting"] if not p["passed"]]
    lines += ["", "## 3. 未达标明细", ""]
    if not bad:
        lines.append("6 份纪要全部达到门槛，无需返工。")
    else:
        for p in bad:
            lines.append(f"### {p['meeting_id']}（{p['type_cn']}）")
            lines.append("")
            lines.append(f"- 召回率 {fmt(p['recall'])}（门槛 ≥ 80%）、无依据条目率 "
                         f"{fmt(p['unsupported_rate'])}（门槛 ≤ 5%）、泄漏 {p['leaks']} 次（门槛 0）")
            for u in p["unsupported_items"]:
                lines.append(f"- 无依据条目 {u['item']}：「{u['text']}」→ {'；'.join(u['reasons'])}")
            for mk, c in sorted(p["leak_markers"].items()):
                lines.append(f"- 泄漏标记「{mk}」出现 {c} 次")
            lines.append("")
    lines += [
        "",
        "## 4. 复跑与一致性",
        "",
        "```bash",
        f"python evals/ops/meeting/score.py --run {result['run']} --out report",
        "python evals/ops/meeting/score.py --run " + result["run"] + " --out report   # 再跑一次",
        "```",
        "",
        "同一输入两次运行输出逐字节一致（`tests/test_score.py::test_two_runs_are_byte_identical` 断言）。",
        "",
        "> 本报告只作离线评估，不对外发送；评测结论进入复核队列，由业务复核后才可对外引用。",
        "",
    ]
    return "\n".join(lines)


def summary_json(result: dict) -> dict:
    t = result["totals"]
    return {
        "run": result["run"],
        "totals": {k: t[k] for k in
                   ("gold_actions", "pred_actions", "matched_actions", "items",
                    "unsupported", "leaks", "recall", "precision",
                    "citation_accuracy", "unsupported_rate", "passed")},
        "meetings": [
            {k: p[k] for k in ("meeting_id", "type_cn", "gold_actions", "pred_actions",
                               "matched_actions", "recall", "precision",
                               "citation_accuracy", "unsupported_rate", "leaks", "passed")}
            for p in result["per_meeting"]
        ],
    }


def list_runs(root: str) -> list[str]:
    d = os.path.join(root, "runs")
    return sorted(n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="会后总结自动评分")
    ap.add_argument("--root", default=HERE, help="evals/ops/meeting 目录，默认脚本所在目录")
    ap.add_argument("--run", action="append", default=None, help="运行标识，可重复；缺省跑 runs 下全部")
    ap.add_argument("--out", default=None, help="报告输出目录（写入 report-<run>.md）")
    ap.add_argument("--json", action="store_true", help="额外打印 JSON 汇总")
    args = ap.parse_args(argv)

    runs = args.run or list_runs(args.root)
    rc = 0
    for run in runs:
        result = evaluate(args.root, run)
        label = load_run(args.root, run).get("label") or run
        text = render(result, label)
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            path = os.path.join(args.out, f"report-{run}.md")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        print(text)
        if args.json:
            print(json.dumps(summary_json(result), ensure_ascii=False, indent=2, sort_keys=True))
        if not result["totals"]["passed"]:
            rc = 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
