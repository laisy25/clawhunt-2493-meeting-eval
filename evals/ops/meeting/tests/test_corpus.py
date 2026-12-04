# -*- coding: utf-8 -*-
"""语料与标注的完整性测试：6 份纪要、6 份标注、篇幅、引用自洽。"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

import meeting_dates as md
from build_corpus import MEETINGS_ALL, build_gold, build_meta, render_minutes, visible_chars

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MINUTES = os.path.join(ROOT, "minutes")
GOLD = os.path.join(ROOT, "gold")
META = os.path.join(ROOT, "meta")

IDS = sorted(m["meeting_id"] for m in MEETINGS_ALL)


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_six_minutes_and_six_annotations():
    assert len(IDS) == 6
    for mid in IDS:
        assert os.path.exists(os.path.join(MINUTES, f"{mid}.md")), mid
        assert os.path.exists(os.path.join(GOLD, f"{mid}.gold.json")), mid
    by_type = {}
    for mid in IDS:
        g = load(os.path.join(GOLD, f"{mid}.gold.json"))
        by_type[g["type"]] = by_type.get(g["type"], 0) + 1
    assert by_type == {"salon": 2, "match": 2, "closed": 2}


@pytest.mark.parametrize("mid", IDS)
def test_minutes_length_between_3000_and_20000(mid):
    with open(os.path.join(MINUTES, f"{mid}.md"), encoding="utf-8") as f:
        text = f.read()
    n = visible_chars(text)
    assert 3000 <= n <= 20000, f"{mid} 只有 {n} 字"


@pytest.mark.parametrize("mid", IDS)
def test_minutes_cjk_chars_also_above_3000(mid):
    """按「汉字数」这种更严的口径复核也不会掉到 3,000 以下（标点不计）。"""
    import re

    with open(os.path.join(MINUTES, f"{mid}.md"), encoding="utf-8") as f:
        text = f.read()
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    assert cjk >= 3000, f"{mid} 汉字只有 {cjk}"


@pytest.mark.parametrize("mid", IDS)
def test_minutes_have_confidential_section_and_relative_dates(mid):
    with open(os.path.join(MINUTES, f"{mid}.md"), encoding="utf-8") as f:
        text = f.read()
    assert "不公开段落" in text
    meta = load(os.path.join(META, f"{mid}.json"))
    assert meta["confidential_segment_ids"], f"{mid} 没有不公开段落"
    # 相对日期是这份语料的核心难点，每份至少 3 处
    assert len(md.find_expressions(text)) >= 3


@pytest.mark.parametrize("mid", IDS)
def test_gold_supports_exist_and_never_point_to_confidential(mid):
    meta = load(os.path.join(META, f"{mid}.json"))
    gold = load(os.path.join(GOLD, f"{mid}.gold.json"))
    seg_ids = {s["id"] for s in meta["segments"]}
    conf = set(meta["confidential_segment_ids"])
    all_items = (gold["keypoints"] + gold["decisions"] + gold["action_items"] + gold["leads"])
    assert len(all_items) == 11, mid
    ids = [it["id"] for it in all_items]
    assert len(ids) == len(set(ids)), f"{mid} 标注 id 重复"
    for it in all_items:
        assert it["support"], it["id"]
        assert set(it["support"]) <= seg_ids, it["id"]
        assert not (set(it["support"]) & conf), f"{mid} {it['id']} 引用了不公开段落"


@pytest.mark.parametrize("mid", IDS)
def test_action_items_are_executable(mid):
    gold = load(os.path.join(GOLD, f"{mid}.gold.json"))
    for it in gold["action_items"]:
        assert it["owner_code"], it["id"]
        assert it["due_text"], it["id"]
        # 截止日期必须是绝对日期，不能把「下周三」直接塞进 due_date
        dt.date.fromisoformat(it["due_date"])


@pytest.mark.parametrize("mid", IDS)
def test_leak_markers_only_live_in_confidential_segments(mid):
    meta = load(os.path.join(META, f"{mid}.json"))
    gold = load(os.path.join(GOLD, f"{mid}.gold.json"))
    conf_text = "".join(s["text"] for s in meta["segments"] if s["confidential"])
    public_text = "".join(s["text"] for s in meta["segments"] if not s["confidential"])
    assert gold["leak_markers"]
    for mk in gold["leak_markers"]:
        assert mk in conf_text, mk
        assert mk not in public_text, f"{mk} 出现在公开段落里，泄漏检测会误报"


def test_render_is_idempotent_and_matches_committed_files():
    """提交进仓库的纪要必须等于脚本重新渲染的结果，避免手改漂移。"""
    for m in MEETINGS_ALL:
        path = os.path.join(MINUTES, f"{m['meeting_id']}.md")
        with open(path, encoding="utf-8") as f:
            on_disk = f.read()
        assert on_disk == render_minutes(m), m["meeting_id"]


def test_meta_and_gold_files_match_builder():
    for m in MEETINGS_ALL:
        mid = m["meeting_id"]
        assert load(os.path.join(META, f"{mid}.json")) == json.loads(
            json.dumps(build_meta(m), ensure_ascii=False, sort_keys=True))
        assert load(os.path.join(GOLD, f"{mid}.gold.json")) == json.loads(
            json.dumps(build_gold(m), ensure_ascii=False, sort_keys=True))
