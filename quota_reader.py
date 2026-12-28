#!/usr/bin/env python3
"""独立额度读数进程：直接用本机 Codex 登录态读取官方用量接口并写入快照文件。

不启动任何子进程、不依赖桌面 UI，锁屏时仍可工作。
数据源与 ChatGPT 桌面端「用量」及 codex-limits 完全一致。
"""

import argparse
import ctypes
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE_DIR = BASE / ".workbuddy" / "quota_guard"
SNAP = STATE_DIR / "snapshot.json"
HISTORY = STATE_DIR / "history.jsonl"
AUTH_FILE = Path.home() / ".codex" / "auth.json"
USAGE_URL = "https://chatgpt.com/backend-api/codex/usage"
HIST_INTERVAL = 55  # 历史采样间隔（秒），保留约 30 天
HIST_KEEP_DAYS = 30


def acquire_reader_mutex():
    """同一时刻只允许一个读数进程，避免界面重启/被强杀后残留多个轮询进程。"""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    handle = k32.CreateMutexW(None, False, "Local\\QuotaGuardReader_SingleInstance")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def parent_alive(pid):
    """父界面进程是否仍存活；父进程被强杀时读数进程自行退出，不留孤儿。"""
    if not pid:
        return True
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
    k32.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def fmt_reset(seconds):
    if seconds is None:
        return None
    try:
        s = max(0, int(seconds))
    except (TypeError, ValueError):
        return None
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def read_once():
    auth = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    tokens = auth.get("tokens") or auth
    access = tokens.get("access_token")
    account = tokens.get("account_id")
    if not access or not account:
        return {"error": "本地 Codex 登录态缺少 access_token / account_id"}

    req = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {access}",
            "ChatGPT-Account-ID": account,
            "OpenAI-Beta": "codex-1",
            "originator": "Codex Desktop",
            "Accept": "application/json",
            "User-Agent": "Codex Desktop",
            "Referer": "https://chatgpt.com/codex/cloud/settings/analytics",
            "Origin": "https://chatgpt.com",
            "Connection": "close",
        },
    )
    # 优先直连：忽略父进程可能继承的临时代理（如 IDE 内置代理失效会返回 502），
    # 直连失败再回退到系统代理，保证双击启动与由 IDE 启动时都能稳定读数。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError):
        with urllib.request.urlopen(req, timeout=15) as resp:
            doc = json.loads(resp.read().decode("utf-8"))

    rl = doc.get("rate_limit") or {}
    primary = rl.get("primary_window") or {}
    secondary = rl.get("secondary_window") or {}

    def remaining(win):
        used = win.get("used_percent")
        return None if used is None else max(0, min(100, round(100 - float(used))))

    return {
        "five": remaining(primary),
        "weekly": remaining(secondary),
        "five_reset": fmt_reset(primary.get("reset_after_seconds")),
        "weekly_reset": fmt_reset(secondary.get("reset_after_seconds")),
        "error": None,
    }


def append_history(data, last_hist):
    """按固定间隔采样历史点，并裁剪超过保留期的旧记录。"""
    now = time.time()
    if last_hist and now - last_hist.get("ts", 0) < HIST_INTERVAL:
        if data.get("five") == last_hist.get("five") and data.get("weekly") == last_hist.get("weekly"):
            return last_hist
    point = {
        "ts": round(now, 1),
        "time": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        "five": data.get("five"),
        "weekly": data.get("weekly"),
    }
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(point, ensure_ascii=False) + "\n")
    # 定期裁剪 30 天以前的数据
    cutoff = now - HIST_KEEP_DAYS * 86400
    if last_hist is None or now - last_hist.get("ts", 0) > 3600:
        try:
            rows = [ln for ln in HISTORY.read_text(encoding="utf-8").splitlines() if ln.strip()]
            keep = [ln for ln in rows if json.loads(ln).get("ts", 0) >= cutoff]
            if len(keep) < len(rows):
                HISTORY.write_text("\n".join(keep) + "\n", encoding="utf-8")
        except Exception:
            pass
    return point


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", type=int, default=0)
    args = parser.parse_args()
    _mutex = acquire_reader_mutex()
    if _mutex is None:
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    last_good = {}
    last_hist = None
    fail_streak = 0
    while True:
        if not parent_alive(args.parent):
            break
        data = None
        for attempt in range(3):
            try:
                data = read_once()
                if not data.get("error"):
                    break
            except urllib.error.HTTPError as exc:
                data = {"error": f"HTTP {exc.code}"}
            except Exception as exc:
                data = {"error": f"{type(exc).__name__}: {exc}"}
            time.sleep(1.2)

        if data.get("error"):
            fail_streak += 1
            merged = dict(last_good)
            merged["error"] = data["error"]
            merged["fail_streak"] = fail_streak
        else:
            last_good = dict(data)
            fail_streak = 0
            merged = dict(data)
            merged["error"] = None
            merged["fail_streak"] = 0
            last_hist = append_history(data, last_hist)

        merged["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tmp = SNAP.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SNAP)
        time.sleep(12)


if __name__ == "__main__":
    main()
