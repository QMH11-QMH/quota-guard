#!/usr/bin/env python3
"""额度历史统计与消耗速率预测。

数据来自 quota_reader.py 写入的 history.jsonl，以及 UI 写入的 events.jsonl。
"""

import csv
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE_DIR = BASE / ".workbuddy" / "quota_guard"
HISTORY = STATE_DIR / "history.jsonl"
EVENTS = STATE_DIR / "events.jsonl"


def load_history(days=30):
    if not HISTORY.exists():
        return []
    cutoff = time.time() - days * 86400
    out = []
    for ln in HISTORY.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
            if d.get("ts", 0) >= cutoff and isinstance(d.get("five"), (int, float)):
                out.append(d)
        except Exception:
            continue
    out.sort(key=lambda x: x["ts"])
    return out


def add_event(kind, detail=""):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": round(time.time(), 1),
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "kind": kind,
        "detail": detail,
    }
    with EVENTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_events(limit=60):
    if not EVENTS.exists():
        return []
    rows = []
    for ln in EVENTS.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:
            continue
    return rows[-limit:][::-1]


def consumption_rate(points, window_min=30):
    """估算最近 window_min 分钟的 5 小时额度消耗速率（百分点/分钟）。

    遇到窗口重置（剩余值明显回升）时只取重置后的片段，避免把重置误算成负消耗。
    返回 (rate, span_min, dropped) 或 None。
    """
    if not points:
        return None
    cutoff = time.time() - window_min * 60
    recent = [p for p in points if p["ts"] >= cutoff]
    if len(recent) < 2:
        return None
    # 找到最后一次窗口重置的位置
    start = 0
    for i in range(1, len(recent)):
        if recent[i]["five"] - recent[i - 1]["five"] >= 8:
            start = i
    seg = recent[start:]
    if len(seg) < 2:
        return None
    span = (seg[-1]["ts"] - seg[0]["ts"]) / 60.0
    dropped = seg[0]["five"] - seg[-1]["five"]
    if span < 2 or dropped <= 0:
        return None
    return (dropped / span, span, dropped)


def daily_usage(points, days=7):
    """按天汇总 5 小时额度的累计消耗百分点与窗口重置次数。"""
    buckets = defaultdict(lambda: {"used": 0.0, "resets": 0})
    for prev, cur in zip(points, points[1:]):
        diff = cur["five"] - prev["five"]
        day = datetime.fromtimestamp(cur["ts"]).strftime("%Y-%m-%d")
        if diff >= 8:
            buckets[day]["resets"] += 1
        elif diff < 0:
            buckets[day]["used"] += -diff
    today = datetime.now().date()
    out = []
    for i in range(days - 1, -1, -1):
        d = datetime.fromtimestamp(time.time() - i * 86400).strftime("%Y-%m-%d")
        b = buckets.get(d, {"used": 0.0, "resets": 0})
        out.append({"date": d, "used": round(b["used"], 1), "resets": b["resets"],
                    "is_today": d == today.strftime("%Y-%m-%d")})
    return out


def export_csv(path):
    points = load_history(days=30)
    path = Path(path)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["时间", "5小时剩余(%)", "每周剩余(%)"])
        for p in points:
            w.writerow([p["time"], p["five"], p.get("weekly")])
    return len(points)


def fmt_minutes(mins):
    if mins is None:
        return "数据积累中"
    m = max(0, int(round(mins)))
    if m < 1:
        return "即将触达"
    h, rem = divmod(m, 60)
    d, h = divmod(h, 24)
    if d:
        return f"约 {d} 天 {h} 小时后"
    if h:
        return f"约 {h} 小时 {rem} 分后"
    return f"约 {m} 分钟后"
