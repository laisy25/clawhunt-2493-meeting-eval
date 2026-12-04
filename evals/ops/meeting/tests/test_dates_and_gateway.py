# -*- coding: utf-8 -*-
"""相对日期解析与网关接口桩的单元测试。"""
from __future__ import annotations

import datetime as dt

import pytest

import gateway_stub as gw
import meeting_dates as md


@pytest.mark.parametrize("expr,base,expected,precision", [
    ("下周三", "2025-11-12", "2025-11-19", "day"),
    ("下下周三", "2025-11-12", "2025-11-26", "day"),
    ("本周五", "2025-11-12", "2025-11-14", "day"),
    ("本月 21 日前", "2025-11-12", "2025-11-21", "day"),
    ("下月 5 日前", "2025-11-19", "2025-12-05", "day"),
    ("月底前", "2025-12-17", "2025-12-31", "month"),
    ("两周内", "2025-11-26", "2025-12-10", "day"),
    ("一周内", "2025-12-17", "2025-12-24", "day"),
    ("下月 9 日前", "2025-12-17", "2026-01-09", "day"),
    ("12 月初", "2025-11-26", "2025-12-10", "decade"),
    ("12 月下旬", "2025-11-26", "2025-12-31", "decade"),
    ("今天", "2025-11-12", "2025-11-12", "day"),
])
def test_parse_relative_dates(expr, base, expected, precision):
    got = md.parse(expr, dt.date.fromisoformat(base))
    assert got is not None, expr
    assert got["date"].isoformat() == expected
    assert got["precision"] == precision


@pytest.mark.parametrize("expr", ["尽快", "近期", "下下周", "13 月初", "本月 32 日前"])
def test_parse_unknown_returns_none(expr):
    assert md.parse(expr, dt.date(2025, 11, 12)) is None


def test_find_expressions_keeps_text_order():
    text = "下周三前给，另外本月 30 日前交，最后两周内回。"
    assert md.find_expressions(text) == ["下周三", "本月 30 日前", "两周内"]


def test_month_rollover_day_is_clamped():
    # 1 月 31 日的「下月 5 日前」要落到 2 月
    got = md.parse("下月 5 日前", dt.date(2026, 1, 31))
    assert got["date"].isoformat() == "2026-02-05"


def test_gateway_stub_requires_offline_flag():
    payload = {"run_id": "baseline", "meeting_ids": ["m1"], "metrics": {"recall": 0.9},
               "report_path": "report/report-baseline.md"}
    with pytest.raises(ValueError):
        gw.submit(payload)
    payload["offline_only"] = True
    out = gw.submit(payload)
    assert out["status"] == "pending_review"
    assert out["review_id"].startswith("rev-")


def test_gateway_stub_digest_is_stable_and_decide_is_single_shot():
    gw.reset()
    payload = {"run_id": "baseline", "meeting_ids": ["m1"], "metrics": {"recall": 0.9},
               "report_path": "report/report-baseline.md", "offline_only": True}
    a = gw.submit(payload)
    b = gw.submit(dict(payload))
    assert a["review_id"] == b["review_id"]           # 同一份产物同一 ID
    assert gw.poll(a["review_id"])["status"] == "pending_review"
    gw.decide(a["review_id"], "approved", "复核通过")
    assert gw.poll(a["review_id"])["status"] == "approved"
    with pytest.raises(ValueError):
        gw.decide(a["review_id"], "rejected")


def test_gateway_stub_missing_field():
    with pytest.raises(ValueError):
        gw.submit({"run_id": "x", "offline_only": True})
