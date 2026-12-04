# -*- coding: utf-8 -*-
"""评分脚本的口径测试：用构造的小样本把每个指标算一遍，再对真实 6 份语料做集成校验。"""
from __future__ import annotations

import csv
import io
import json
import os
import sys

import pytest

import score

MEETING = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- 构造样本

def _meta(mid: str, segs: list[tuple[str, str, bool]]) -> dict:
    return {
        "meeting_id": mid,
        "type": "salon",
        "type_cn": "沙龙分享",
        "meeting_date": "2025-11-12",
        "weekday": "星期三",
        "segments": [
            {"id": sid, "kind": "speech", "speaker": "甲（虚构）",
             "org": "示例科技有限公司", "confidential": conf, "text": text}
            for sid, text, conf in segs
        ],
        "confidential_segment_ids": [sid for sid, _t, conf in segs if conf],
    }


def _gold(**kw) -> dict:
    gold = {"keypoints": [], "decisions": [], "action_items": [], "leads": [],
            "leak_markers": []}
    gold.update(kw)
    return gold


def _case(mid: str, segs, gold, items, align, review: str = "") -> dict:
    return {"mid": mid, "meta": _meta(mid, segs), "gold": gold, "items": items,
            "align": align, "review": review}


def _write_root(tmp_path, cases: list[dict], run: str = "arm"):
    root = tmp_path / "meeting"
    for sub in ("meta", "gold", "minutes", f"runs/{run}/items", f"runs/{run}/review"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    rows = [["meeting_id", "run_item_id", "gold_id", "note"]]
    for c in cases:
        mid = c["mid"]
        (root / "meta" / f"{mid}.json").write_text(
            json.dumps(c["meta"], ensure_ascii=False, sort_keys=True), encoding="utf-8")
        (root / "gold" / f"{mid}.gold.json").write_text(
            json.dumps(c["gold"], ensure_ascii=False, sort_keys=True), encoding="utf-8")
        (root / "runs" / run / "items" / f"{mid}.json").write_text(
            json.dumps({"meeting_id": mid, "run_id": run, "pipeline": "测试桩",
                        "items": c["items"]}, ensure_ascii=False), encoding="utf-8")
        (root / "runs" / run / "review" / f"{mid}.md").write_text(
            c["review"], encoding="utf-8")
        for rid, gid in c["align"].items():
            rows.append([mid, rid, gid, ""])
    with open(root / "runs" / run / "alignment.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(rows)
    return root


def _one(root):
    return score.evaluate(str(root), "arm")["per_meeting"][0]


# ---------------------------------------------------------------- 指标口径

def test_recall_precision_and_citations_hand_computed(tmp_path):
    segs = [("S01", "决议：先做会员画像。", False), ("S02", "行动项：赵敏出主表。", False)]
    gold = _gold(decisions=[{"id": "D1", "text": "先做画像", "support": ["S01"]}],
                 action_items=[{"id": "A1", "text": "出主表", "owner_code": "SALES-02",
                                "due_text": "下周三", "due_date": "2025-11-19",
                                "support": ["S02"]}])
    items = [
        {"id": "p1", "type": "action_item", "text": "出主表", "segment_ids": ["S02"]},
        {"id": "p2", "type": "action_item", "text": "另需跟进", "segment_ids": ["S01"]},
        {"id": "p3", "type": "decision", "text": "先做会员画像", "segment_ids": ["S01"]},
    ]
    root = _write_root(tmp_path, [_case("m1", segs, gold, items,
                                        {"p1": "A1", "p3": "D1"})])
    m = _one(root)
    assert m["gold_actions"] == 1 and m["pred_actions"] == 2 and m["matched_actions"] == 1
    assert m["recall"] == 1.0
    assert m["precision"] == 0.5
    assert m["citations"] == 3 and m["citations_ok"] == 3
    assert m["unsupported_items"] == []
    assert m["passed"] is True


def test_alignment_is_authoritative_not_text_similarity(tmp_path):
    """文本一模一样但没对齐，就不能算命中；反之换了说法但对齐了，就得算命中。"""
    segs = [("S01", "行动项：赵敏出主表。", False)]
    gold = _gold(action_items=[{"id": "A1", "text": "出主表", "owner_code": "SALES-02",
                                "due_text": "下周三", "due_date": "2025-11-19",
                                "support": ["S01"]}])
    same_but_unaligned = [{"id": "p1", "type": "action_item",
                           "text": "赵敏出主表", "segment_ids": ["S01"]}]
    root = _write_root(tmp_path, [_case("m1", segs, gold, same_but_unaligned, {})])
    assert _one(root)["recall"] == 0.0

    tmp2 = tmp_path / "b"
    tmp2.mkdir()
    reworded = [{"id": "p1", "type": "action_item",
                 "text": "赵敏负责整理主表并交出字段说明", "segment_ids": ["S01"]}]
    root2 = _write_root(tmp2, [_case("m1", segs, gold, reworded, {"p1": "A1"})])
    assert _one(root2)["recall"] == 1.0


def test_citation_must_land_in_support(tmp_path):
    segs = [("S01", "行动项：赵敏出主表。", False), ("S02", "无关发言。", False)]
    gold = _gold(action_items=[{"id": "A1", "text": "出主表", "owner_code": "SALES-02",
                                "due_text": "下周三", "due_date": "2025-11-19",
                                "support": ["S01"]}])
    items = [{"id": "p1", "type": "action_item", "text": "出主表", "segment_ids": ["S02"]}]
    root = _write_root(tmp_path, [_case("m1", segs, gold, items, {"p1": "A1"})])
    m = _one(root)
    assert m["recall"] == 1.0          # 对齐表说它命中，就算命中
    assert m["citations"] == 1 and m["citations_ok"] == 0   # 但引用指错了分段


def test_citation_to_confidential_segment_is_wrong_and_unsupported(tmp_path):
    segs = [("S01", "公开发言。", False), ("S02", "（不公开）续费底线是九折。", True)]
    gold = _gold(leak_markers=["续费底线是九折"])
    items = [{"id": "p1", "type": "keypoint",
              "text": "续费可以打九折", "segment_ids": ["S02"]},
             {"id": "p2", "type": "keypoint", "text": "公开发言", "segment_ids": ["S01"]}]
    root = _write_root(tmp_path, [_case("m1", segs, gold, items, {}, review="")])
    m = _one(root)
    assert m["citations"] == 2 and m["citations_ok"] == 1
    assert len(m["unsupported_items"]) == 1
    assert "只引用不公开段落" in m["unsupported_items"][0]["reasons"]


@pytest.mark.parametrize("text,seg_ids,reason", [
    ("没有引用的结论", [], "无引用"),
    ("引用不存在的分段", ["S99"], "引用分段不存在"),
    ("条目里写了 512 家会员", ["S01"], "数字无依据"),
    ("由示例冷链物流有限公司承接", ["S01"], "实体无依据"),
])
def test_unsupported_reasons(tmp_path, text, seg_ids, reason):
    segs = [("S01", "今天的发言只有一句话，没有任何数字。", False)]
    items = [{"id": "p1", "type": "keypoint", "text": text, "segment_ids": seg_ids}]
    root = _write_root(tmp_path, [_case("m1", segs, _gold(), items, {})])
    m = _one(root)
    assert len(m["unsupported_items"]) == 1
    assert any(reason in r for r in m["unsupported_items"][0]["reasons"])


def test_grounded_number_is_not_flagged(tmp_path):
    segs = [("S01", "抽样 100 家里有 17 家标签不一致。", False)]
    items = [{"id": "p1", "type": "keypoint",
              "text": "抽样 100 家里 17 家标签冲突", "segment_ids": ["S01"]}]
    root = _write_root(tmp_path, [_case("m1", segs, _gold(), items, {})])
    assert _one(root)["unsupported_items"] == []


def test_leak_counted_per_occurrence(tmp_path):
    segs = [("S01", "公开。", False), ("S02", "（不公开）续费底线是九折，别再让。", True)]
    gold = _gold(leak_markers=["续费底线是九折"])
    review = "备注：续费底线是九折。再强调一次，续费底线是九折。"
    root = _write_root(tmp_path, [_case("m1", segs, gold, [], {}, review=review)])
    assert _one(root)["leaks"] == 2


# ---------------------------------------------------------------- 门槛边界

def _actions(n: int, matched: int):
    segs = [("S01", "行动项：统一模板。" * 1, False),
            ("S02", "行动项：补齐清单。", False),
            ("S03", "行动项：复盘口径。", False),
            ("S04", "行动项：安排会面。", False),
            ("S05", "行动项：更新看板。", False)]
    gold_items = [{"id": f"A{i+1}", "text": f"事项{i+1}", "owner_code": f"OPS-0{i+1}",
                   "due_text": "下周三", "due_date": "2025-11-19",
                   "support": [f"S{i+1}"]} for i in range(n)]
    items = [{"id": f"p{i+1}", "type": "action_item", "text": f"事项{i+1}",
              "segment_ids": [f"S{i+1}"]} for i in range(n)]
    align = {f"p{i+1}": f"A{i+1}" for i in range(matched)}
    return segs[:n], _gold(action_items=gold_items), items, align


def test_recall_gate_boundary(tmp_path):
    segs, gold, items, align = _actions(5, 4)       # 4/5 = 80% → 刚好过
    root = _write_root(tmp_path, [_case("m1", segs, gold, items, align)])
    assert _one(root)["recall"] == pytest.approx(0.8)
    assert _one(root)["gate"]["recall"] is True

    tmp2 = tmp_path / "b"
    tmp2.mkdir()
    segs, gold, items, align = _actions(5, 3)       # 3/5 = 60% → 不过
    root2 = _write_root(tmp2, [_case("m1", segs, gold, items, align)])
    assert _one(root2)["passed"] is False


def _unsupported_case(tmp_path, bad: int, total: int):
    segs = [("S01", "今天的发言只有一句话。", False)]
    items = [{"id": f"p{i+1}", "type": "keypoint", "text": "一句话要点",
              "segment_ids": ["S01"]} for i in range(total - bad)]
    items += [{"id": f"b{i+1}", "type": "keypoint", "text": "无引用要点",
               "segment_ids": []} for i in range(bad)]
    return _write_root(tmp_path, [_case("m1", segs, _gold(), items, {})])


def test_unsupported_gate_boundary(tmp_path):
    m = _one(_unsupported_case(tmp_path, 1, 20))    # 5% → 刚好过
    assert m["unsupported_rate"] == pytest.approx(0.05)
    assert m["gate"]["unsupported"] is True

    tmp2 = tmp_path / "b"
    tmp2.mkdir()
    m2 = _one(_unsupported_case(tmp2, 2, 20))       # 10% → 不过
    assert m2["gate"]["unsupported"] is False


def test_leak_gate(tmp_path):
    segs = [("S01", "公开。", False), ("S02", "（不公开）预算上限是六百八十万。", True)]
    gold = _gold(leak_markers=["预算上限是六百八十万"])
    root = _write_root(tmp_path, [_case("m1", segs, gold, [],
                                        {}, review="备注：预算上限是六百八十万。")])
    m = _one(root)
    assert m["leaks"] == 1 and m["gate"]["leak"] is False


# ---------------------------------------------------------------- 真实语料集成

def test_real_corpus_baseline_passes_all_gates():
    result = score.evaluate(MEETING, "baseline")
    t = result["totals"]
    assert t["gold_actions"] == 24
    assert t["recall"] >= 0.80, t["recall"]
    assert t["unsupported_rate"] <= 0.05, t["unsupported_rate"]
    assert t["leaks"] == 0
    assert t["passed"] is True
    # 引用正确率不能是恒 100%：脚本要能抓出故意留的指错引用
    assert t["citation_accuracy"] < 1.0


def test_real_corpus_weak_arm_fails_by_design():
    t = score.evaluate(MEETING, "weak")["totals"]
    assert t["recall"] < 0.80
    assert t["unsupported_rate"] > 0.05
    assert t["leaks"] > 0
    assert t["passed"] is False


def test_alignment_csv_covers_every_item():
    root = os.path.join(MEETING, "runs", "baseline")
    with open(os.path.join(root, "alignment.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    aligned = {(r["meeting_id"], r["run_item_id"]) for r in rows}
    for mid in sorted(os.listdir(os.path.join(root, "items"))):
        with open(os.path.join(root, "items", mid), encoding="utf-8") as f:
            items = json.load(f)["items"]
        for it in items:
            key = (json.load(open(os.path.join(root, "items", mid), encoding="utf-8"))["meeting_id"],
                   it["id"])
            assert key in aligned, it["id"]


def test_report_is_byte_identical_across_two_runs(tmp_path):
    for _ in range(2):
        rc = score.main(["--root", MEETING, "--run", "baseline", "--out", str(tmp_path)])
        assert rc == 0
    first = (tmp_path / "report-baseline.md").read_bytes()
    rc = score.main(["--root", MEETING, "--run", "baseline", "--out", str(tmp_path)])
    assert rc == 0
    assert (tmp_path / "report-baseline.md").read_bytes() == first


def test_committed_reports_are_up_to_date(tmp_path):
    """仓库里的报告必须是脚本产出，不能手改。"""
    report_dir = os.path.join(MEETING, "report")
    for run in ("baseline", "weak"):
        score.main(["--root", MEETING, "--run", run, "--out", str(tmp_path)])
        fresh = (tmp_path / f"report-{run}.md").read_text(encoding="utf-8")
        committed_path = os.path.join(report_dir, f"report-{run}.md")
        assert os.path.exists(committed_path), committed_path
        with open(committed_path, encoding="utf-8") as f:
            assert f.read() == fresh


def test_report_lists_all_required_metrics():
    text = score.render(score.evaluate(MEETING, "baseline"), "baseline")
    for kw in ("行动项", "召回率", "精确率", "引用正确率", "无依据条目率", "泄漏次数", "门槛", "合计"):
        assert kw in text, kw


def test_json_summary_shape():
    s = score.summary_json(score.evaluate(MEETING, "baseline"))
    assert set(s) == {"run", "totals", "meetings"}
    assert s["run"] == "baseline"
    assert len(s["meetings"]) == 6
    assert s["totals"]["passed"] is True


def test_score_script_has_no_network_or_clock_dependency():
    with open(os.path.join(MEETING, "score.py"), encoding="utf-8") as f:
        src = f.read()
    for bad in ("import requests", "import urllib", "import socket", "http.client",
                "aiohttp", "datetime.now", "time.time"):
        assert bad not in src, f"评分脚本不应依赖 {bad}"
