#!/usr/bin/env python3
"""读取本机 Codex / GPT 桌面端与 CLI 的聊天会话，供守护器一键托管。

会话索引与 rollout 均位于 ~/.codex；桌面端与 CLI 共用同一 thread_id，
因此可由 `codex exec resume --json <thread_id>` 直接接管同一个聊天。
"""

import json
import os
from datetime import datetime
from pathlib import Path

CODEX_HOME = Path.home() / ".codex"
INDEX_FILE = CODEX_HOME / "session_index.jsonl"
SESSIONS_DIR = CODEX_HOME / "sessions"


def _parse_ts(s):
    if not s:
        return 0.0
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _local_str(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _index():
    out = {}
    if not INDEX_FILE.exists():
        return out
    try:
        with INDEX_FILE.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                sid = d.get("id")
                if not sid:
                    continue
                ts = _parse_ts(d.get("updated_at"))
                name = (d.get("thread_name") or "").strip()
                prev = out.get(sid)
                if prev is None or ts >= prev["ts"]:
                    out[sid] = {"ts": ts, "name": name or (prev["name"] if prev else "")}
    except Exception:
        pass
    return out


def _scan_rollouts():
    """扫描 rollout 首行 session_meta，补齐 cwd / 来源 / 活跃时间。"""
    meta = {}
    if not SESSIONS_DIR.exists():
        return meta
    for root, _dirs, files in os.walk(SESSIONS_DIR):
        for fn in files:
            if not fn.startswith("rollout-") or not fn.endswith(".jsonl"):
                continue
            p = Path(root) / fn
            sid = fn.rsplit("-", 1)[-1].replace(".jsonl", "")
            cwd = origin = source = ""
            ts = 0.0
            try:
                with p.open("r", encoding="utf-8", errors="replace") as f:
                    d = json.loads(f.readline(200000))
                pl = d.get("payload") or {}
                sid = pl.get("id") or pl.get("session_id") or sid
                cwd = pl.get("cwd") or ""
                origin = pl.get("originator") or ""
                source = pl.get("source") or ""
                ts = _parse_ts(pl.get("timestamp"))
            except Exception:
                pass
            try:
                ts = max(ts, p.stat().st_mtime)
            except Exception:
                pass
            meta[sid] = {"cwd": cwd, "originator": origin, "source": source, "ts": ts}
    return meta


def list_sessions(limit=80):
    """返回最近活跃会话，按时间倒序。"""
    idx = _index()
    metas = _scan_rollouts()
    rows = []
    for sid in set(idx) | set(metas):
        i = idx.get(sid, {})
        m = metas.get(sid, {})
        ts = max(i.get("ts", 0), m.get("ts", 0))
        origin = m.get("originator") or ""
        name = i.get("name") or ("Codex 聊天" if origin else "会话")
        rows.append({
            "id": sid,
            "name": name,
            "ts": ts,
            "updated": _local_str(ts),
            "cwd": m.get("cwd", ""),
            "originator": origin,
            "source": m.get("source", ""),
        })
    rows.sort(key=lambda r: r["ts"], reverse=True)
    return rows[:limit]


def get_session(thread_id):
    for r in list_sessions(limit=600):
        if r["id"] == thread_id:
            return r
    return {"id": thread_id, "name": "Codex 聊天", "cwd": "", "originator": ""}


def display_label(s):
    origin = s.get("originator") or ""
    tag = "桌面端" if "Desktop" in origin else ("CLI" if origin else "")
    name = (s.get("name") or "未命名聊天").replace("\n", " ")[:42]
    return f"{s.get('updated', '')} · {name}" + (f" [{tag}]" if tag else "")


def _rollout_path(thread_id):
    if not SESSIONS_DIR.exists():
        return None
    best = None
    best_mtime = 0.0
    for root, _dirs, files in os.walk(SESSIONS_DIR):
        for fn in files:
            if not fn.startswith("rollout-") or not fn.endswith(".jsonl"):
                continue
            if thread_id not in fn:
                continue
            p = Path(root) / fn
            try:
                mtime = p.stat().st_mtime
            except Exception:
                continue
            if mtime > best_mtime:
                best, best_mtime = p, mtime
    # CLI 会话文件名外层 UUID 可能与 thread_id 不同，再按首行 session_meta 匹配
    if best is not None:
        return best
    for root, _dirs, files in os.walk(SESSIONS_DIR):
        for fn in files:
            if not fn.startswith("rollout-") or not fn.endswith(".jsonl"):
                continue
            p = Path(root) / fn
            try:
                with p.open("r", encoding="utf-8", errors="replace") as f:
                    d = json.loads(f.readline(200000))
                pl = d.get("payload") or {}
                if pl.get("id") == thread_id or pl.get("session_id") == thread_id:
                    return p
            except Exception:
                continue
    return None


def get_session_prompt(thread_id):
    """提取会话中最后一条真实用户诉求及附件路径，供「新会话执行」绕开桌面端占用。"""
    import re
    p = _rollout_path(thread_id)
    if p is None:
        return ""
    last_user = ""
    attachments = []
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line[:300000])
                except Exception:
                    continue
                pl = d.get("payload") or {}
                if d.get("type") != "response_item" or pl.get("type") != "message" or pl.get("role") != "user":
                    continue
                c = pl.get("content")
                parts = []
                if isinstance(c, list):
                    parts = [x.get("text", "") for x in c
                             if isinstance(x, dict) and x.get("type") == "input_text"]
                elif isinstance(c, str):
                    parts = [c]
                txt = "\n".join(parts)
                for m in re.finditer(r"##\s*.+?:\s*(.+?)\s*$", txt, re.M):
                    path = m.group(1).strip().strip('"')
                    if re.match(r"^[A-Za-z]:[\\/]|/", path) and Path(path).exists():
                        if path not in attachments:
                            attachments.append(path)
                clean = re.sub(r"<environment_context>.*?</environment_context>", "", txt, flags=re.S)
                clean = re.sub(r"<[^>]+>", " ", clean)
                clean = re.sub(r"^\s*# Files mentioned by the user:.*?(?=\n## My request:|\Z)",
                               "", clean, flags=re.S).strip()
                clean = re.sub(r"\s+", " ", clean).strip()
                if clean and not clean.startswith("继续刚才被暂停的任务"):
                    last_user = clean
    except Exception:
        return ""
    if not last_user:
        return ""
    if attachments:
        last_user += "\n参考文件：" + "、".join(attachments)
    return last_user[:1200]
