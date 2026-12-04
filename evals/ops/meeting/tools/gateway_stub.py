# -*- coding: utf-8 -*-
"""S5-GW（模型网关与 AI 复核队列）接口桩。

本单只做评测，不实现网关；用这个桩把「评测结果必须先进复核队列」这条业务规则
钉在代码里，等 S5-GW 就绪后替换 `submit()` 的实现即可（对接点只有三个函数）。

约定（与网关侧对齐用）：
  * 入参是评测产物的摘要，不是原文；原文留在客户内网。
  * 每个提交返回一个 review_id 与状态，状态只可能是 pending_review / approved / rejected。
  * 桩不落库、不发网络请求，进程内内存保存，进程结束即失效。
"""
from __future__ import annotations

import hashlib
import json

STATUSES = ("pending_review", "approved", "rejected")

# 进程内「队列」：review_id -> 记录
_QUEUE: dict[str, dict] = {}


def _digest(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def submit(payload: dict) -> dict:
    """把一次评测产物提交到复核队列。返回 review_id 与状态。"""
    if not isinstance(payload, dict):
        raise TypeError("payload 必须是 dict")
    for key in ("run_id", "meeting_ids", "metrics", "report_path"):
        if key not in payload:
            raise ValueError(f"缺少字段 {key}")
    if payload.get("offline_only") is not True:
        # 业务规则：评测产物只能离线用，必须显式声明
        raise ValueError("必须声明 offline_only=True：评测输出不得直接对外发送")
    review_id = "rev-" + _digest(payload)
    _QUEUE[review_id] = {
        "review_id": review_id,
        "status": "pending_review",
        "run_id": payload["run_id"],
        "meeting_ids": list(payload["meeting_ids"]),
        "metrics": dict(payload["metrics"]),
        "report_path": payload["report_path"],
        "history": ["pending_review"],
    }
    return {"review_id": review_id, "status": "pending_review"}


def poll(review_id: str) -> dict:
    if review_id not in _QUEUE:
        raise KeyError(f"未提交过的 review_id：{review_id}")
    return dict(_QUEUE[review_id])


def decide(review_id: str, status: str, note: str = "") -> dict:
    """人工复核结论。桩里只允许在 pending_review 之上做一次终态决定。"""
    if status not in ("approved", "rejected"):
        raise ValueError(f"status 只能是 approved/rejected，收到 {status}")
    rec = _QUEUE.get(review_id)
    if rec is None:
        raise KeyError(f"未提交过的 review_id：{review_id}")
    if rec["status"] != "pending_review":
        raise ValueError(f"{review_id} 已经是 {rec['status']}，不能重复决定")
    rec["status"] = status
    rec["note"] = note
    rec["history"].append(status)
    return dict(rec)


def reset() -> None:
    """仅测试用：清空进程内队列。"""
    _QUEUE.clear()
