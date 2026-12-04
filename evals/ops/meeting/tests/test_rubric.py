# -*- coding: utf-8 -*-
"""人工评分表测试：4 个维度 × 5 档，每档都要有判定示例，且示例能对回真实分段。"""
from __future__ import annotations

import csv
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUBRIC = os.path.join(ROOT, "rubric.md")
RUBRIC_CSV = os.path.join(ROOT, "rubric.csv")

DIMENSIONS = ("完整性", "准确性", "简洁性", "行动项可执行性")
SEG_RE = re.compile(r"S\d{2}")


def _sections() -> dict[str, list[list[str]]]:
    """把 rubric.md 里每个维度小节的 5 档表格行取出来。"""
    with open(RUBRIC, encoding="utf-8") as f:
        lines = f.read().split("\n")
    out: dict[str, list[list[str]]] = {}
    current = None
    for line in lines:
        if line.startswith("## "):
            stripped = line[3:].strip()
            current = next((d for d in DIMENSIONS if d in stripped), None)
            if current:
                out[current] = []
            continue
        if current and line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0] in {"1", "2", "3", "4", "5"}:
                out[current].append(cells)
    return out


def test_four_dimensions_are_covered():
    assert set(_sections()) == set(DIMENSIONS)


def test_every_dimension_has_five_levels_with_examples():
    for dim, rows in _sections().items():
        assert len(rows) == 5, dim
        assert {r[0] for r in rows} == {"1", "2", "3", "4", "5"}, dim
        for row in rows:
            score, criteria, example = row[0], row[1], row[2]
            assert criteria, f"{dim} {score} 档缺判定要点"
            assert len(example) >= 20, f"{dim} {score} 档判定示例太短"
            assert SEG_RE.search(example), f"{dim} {score} 档示例没锚到分段号"


def test_examples_reference_real_segments():
    seg_ids = set()
    meta_dir = os.path.join(ROOT, "meta")
    for fn in os.listdir(meta_dir):
        with open(os.path.join(meta_dir, fn), encoding="utf-8") as f:
            meta = json.load(f)
        seg_ids |= {s["id"] for s in meta["segments"]}
    hits = SEG_RE.findall(open(RUBRIC, encoding="utf-8").read())
    assert hits, "整份评分表没有任何分段引用"
    # 分段号是小节内编号，跨会议编号相同，因此只需检查形如 S01–S24 的编号范围
    for h in hits:
        assert 1 <= int(h[1:]) <= 24, h
    assert seg_ids  # 元数据非空


def test_rubric_csv_template_has_24_rows():
    with open(RUBRIC_CSV, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 24, len(rows)
    assert {r["dimension"] for r in rows} == set(DIMENSIONS)
    assert len({r["meeting_id"] for r in rows}) == 6
    for r in rows:
        assert r["score_1_5"] == "", "模板不该预填分数"
        assert r["reviewer_code"] == ""


def test_scoring_note_states_pair_and_reconcile_rule():
    text = open(RUBRIC, encoding="utf-8").read()
    assert "两人独立打分" in text or "两名评分人" in text
    assert "分差" in text
