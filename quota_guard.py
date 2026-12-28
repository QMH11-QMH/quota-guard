#!/usr/bin/env python3
"""ChatGPT 桌面端额度监测与任务暂停/续跑守护器。

通过 Windows UI Automation 读取桌面端「用量」弹窗中的剩余百分比，
在额度低于或等于阈值时停止正在执行的 Codex 任务并保存断点，
在额度恢复后自动向当前对话投递续跑指令。

用法:
    python quota_guard.py                     # 默认阈值 2%，每 10 秒轮询
    python quota_guard.py --threshold 2 --interval 10
    python quota_guard.py --dry-run           # 只监测记录，不执行暂停/继续
    python quota_guard.py --status            # 查看当前状态并退出
    python quota_guard.py --stop              # 停止后台守护进程
"""

import argparse
import ctypes
import json
import os
import re
import signal
import sys
import time
import winsound
from datetime import datetime
from pathlib import Path

from pywinauto import Desktop

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / ".workbuddy" / "quota_guard"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "quota_guard.log"
CHECKPOINT_FILE = STATE_DIR / "checkpoint.md"
PID_FILE = STATE_DIR / "guard.pid"

DEFAULT_RESUME_PROMPT = (
    "继续刚才被暂停的任务。先检查当前工作目录、已生成的文件与实验结果，"
    "确认哪些部分已经完成，然后从断点继续，不要重复已完成的工作。"
)

# 中文 / 英文用量菜单项匹配
FIVE_HOUR_RE = re.compile(r"(?:5\s*小时|5-hour|five-hour).*?(?:剩余|left|remaining)\s*(\d+)\s*%", re.I)
WEEKLY_RE = re.compile(r"(?:每周|weekly).*?(?:剩余|left|remaining)\s*(\d+)\s*%", re.I)
ANY_PCT_RE = re.compile(r"(\d+)\s*%")


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg, state=None):
    line = f"[{now_str()}] {msg}"
    print(line, flush=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    if state is not None:
        save_state(state)


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "status": "RUNNING",
        "five_hour_remaining": None,
        "weekly_remaining": None,
        "last_check": None,
        "paused_at": None,
        "resumed_at": None,
        "pause_count": 0,
        "resume_count": 0,
        "last_action": None,
    }


def get_window():
    for w in Desktop(backend="uia").windows():
        if w.window_text().strip() == "ChatGPT":
            return w
    return None


def find_controls(w):
    """一次性遍历窗口，返回所需控件。"""
    usage_btn = None
    stop_btn = None
    edit = None
    menu_items = []
    tail_texts = []
    for e in w.descendants():
        try:
            ct = e.element_info.control_type
            name = e.window_text().strip()
            if ct == "Button" and name == "用量" and usage_btn is None:
                usage_btn = e
            elif ct == "Button" and name == "停止" and stop_btn is None:
                stop_btn = e
            elif ct == "Edit" and edit is None:
                edit = e
            elif ct == "MenuItem" and ("剩余" in name or "left" in name.lower() or "remaining" in name.lower()):
                menu_items.append(name)
            elif ct == "Text" and 0 < len(name) < 200:
                tail_texts.append(name)
        except Exception:
            continue
    return usage_btn, stop_btn, edit, menu_items, tail_texts


def read_quota(w, controls=None):
    """读取剩余额度。返回 (five_hour, weekly, raw, controls)。"""
    usage_btn, stop_btn, edit, menu_items, tail_texts = controls or find_controls(w)
    opened_by_us = False

    def parse(items):
        five = weekly = None
        for item in items:
            m = FIVE_HOUR_RE.search(item)
            if m:
                five = int(m.group(1))
                continue
            m = WEEKLY_RE.search(item)
            if m:
                weekly = int(m.group(1))
                continue
        # 兼容仅有一行带百分比的简化显示
        if five is None and len(items) == 1:
            m = ANY_PCT_RE.search(items[0])
            if m:
                five = int(m.group(1))
        return five, weekly

    five, weekly = parse(menu_items)
    if five is None:
        if usage_btn is None:
            return None, None, [], (usage_btn, stop_btn, edit, menu_items, tail_texts)
        try:
            usage_btn.click_input()
            opened_by_us = True
            time.sleep(0.7)
            _, _, _, items2, texts2 = find_controls(w)
            five, weekly = parse(items2)
            menu_items = items2
            tail_texts = texts2
        except Exception as exc:
            log(f"打开用量弹窗失败: {exc}")

    if opened_by_us:
        try:
            if usage_btn is not None:
                usage_btn.click_input()
        except Exception:
            pass

    return five, weekly, menu_items, (usage_btn, stop_btn, edit, menu_items, tail_texts)


def set_clipboard(text):
    import win32clipboard
    import win32con
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                old = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            except Exception:
                old = None
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            win32clipboard.CloseClipboard()
            return old
        except Exception:
            time.sleep(0.2)
    return None


def send_message(w, edit, text):
    """把续跑指令粘贴到当前对话输入框并发送。"""
    from pywinauto.keyboard import send_keys
    old = set_clipboard(text)
    try:
        if edit is None:
            raise RuntimeError("未找到输入框")
        try:
            edit.click_input()
        except Exception:
            edit.set_focus()
        time.sleep(0.2)
        send_keys("^a", pause=0.05)
        send_keys("^v", pause=0.15)
        time.sleep(0.2)
        send_keys("{ENTER}")
        log("已向当前对话投递续跑指令")
    finally:
        if old is not None:
            try:
                set_clipboard(old)
            except Exception:
                pass


def write_checkpoint(state, tail_texts):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 任务断点记录",
        "",
        f"- 暂停时间：{state['paused_at']}",
        f"- 触发时 5 小时额度剩余：{state['five_hour_remaining']}%",
        f"- 触发时每周额度剩余：{state['weekly_remaining']}%",
        f"- 累计暂停次数：{state['pause_count']}",
        "",
        "## 暂停前界面最后若干条文本",
        "",
    ]
    lines += [f"- {t}" for t in tail_texts[-12:]]
    lines += ["", "## 续跑提示词", "", state.get("resume_prompt", DEFAULT_RESUME_PROMPT), ""]
    CHECKPOINT_FILE.write_text("\n".join(lines), encoding="utf-8")


def notify():
    try:
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass


def do_pause(w, state, controls, dry_run):
    _, stop_btn, _, _, tail_texts = controls
    state["paused_at"] = now_str()
    state["pause_count"] += 1
    state["last_action"] = "PAUSE"
    state["status"] = "PAUSED"
    state["resume_prompt"] = DEFAULT_RESUME_PROMPT
    write_checkpoint(state, tail_texts)
    if dry_run:
        log("DRY-RUN: 达到暂停条件（未执行停止）", state)
        return
    clicked = False
    if stop_btn is not None:
        try:
            stop_btn.click_input()
            clicked = True
        except Exception as exc:
            log(f"点击停止按钮失败: {exc}")
    log(f"额度 <= 阈值，已暂停任务（停止按钮点击={'成功' if clicked else '未执行/未找到'}），断点见 {CHECKPOINT_FILE}", state)
    notify()


def do_resume(w, state, controls, dry_run):
    _, _, edit, _, _ = controls
    state["resumed_at"] = now_str()
    state["resume_count"] += 1
    state["last_action"] = "RESUME"
    state["status"] = "RUNNING"
    if dry_run:
        log("DRY-RUN: 达到继续条件（未投递续跑指令）", state)
        return
    try:
        send_message(w, edit, state.get("resume_prompt", DEFAULT_RESUME_PROMPT))
    except Exception as exc:
        log(f"投递续跑指令失败: {exc}", state)
        return
    log("额度 > 阈值，已自动继续任务", state)
    notify()


def main():
    ap = argparse.ArgumentParser(description="ChatGPT 桌面端额度监测与任务暂停/续跑")
    ap.add_argument("--threshold", type=float, default=2.0, help="暂停阈值（剩余百分比，默认 2）")
    ap.add_argument("--interval", type=float, default=10.0, help="轮询间隔秒数（默认 10）")
    ap.add_argument("--confirm", type=int, default=2, help="连续确认次数（默认 2）")
    ap.add_argument("--dry-run", action="store_true", help="只监测记录，不执行暂停/继续")
    ap.add_argument("--status", action="store_true", help="打印当前状态并退出")
    ap.add_argument("--stop", action="store_true", help="停止后台守护进程")
    args = ap.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)

    if args.stop:
        if PID_FILE.exists():
            try:
                pid = int(PID_FILE.read_text().strip())
                os.kill(pid, signal.SIGTERM)
                print(f"已向守护进程 {pid} 发送停止信号")
            except Exception as exc:
                print(f"无法停止进程: {exc}")
            PID_FILE.unlink(missing_ok=True)
        else:
            print("未找到运行中的守护进程")
        return

    if args.status:
        print(json.dumps(load_state(), ensure_ascii=False, indent=2))
        return

    # 单实例保护：避免重复启动导致多次点击停止/发送消息
    if PID_FILE.exists():
        try:
            old_pid = int(PID_FILE.read_text().strip())
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, old_pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                print(f"守护器已在运行 (PID {old_pid})，本次退出")
                return
        except Exception:
            pass
        PID_FILE.unlink(missing_ok=True)

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    state = load_state()
    log(f"守护器启动：阈值 <= {args.threshold}% 暂停，> {args.threshold}% 继续；间隔 {args.interval}s；当前状态 {state['status']}", state)

    consecutive = {"pause": 0, "resume": 0}
    fail_count = 0
    running = True

    def handle_stop(signum, frame):
        nonlocal running
        running = False
        log("收到停止信号，守护器退出")

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    try:
        while running:
            try:
                w = get_window()
                if w is None:
                    log("ChatGPT 桌面端窗口未找到，等待重试")
                    time.sleep(args.interval)
                    continue

                controls = find_controls(w)
                five, weekly, raw, controls = read_quota(w, controls)
                if five is None:
                    fail_count += 1
                    if fail_count % 6 == 1:
                        log(f"未能读取 5 小时额度（菜单项={raw}），等待重试")
                    if fail_count % 6 == 0:
                        # 窗口可能处于后台/息屏状态，定期尝试激活一次以自愈
                        try:
                            w.set_focus()
                            time.sleep(0.5)
                        except Exception:
                            pass
                    time.sleep(args.interval)
                    continue

                fail_count = 0
                effective = five if weekly is None else min(five, weekly)
                state["five_hour_remaining"] = five
                state["weekly_remaining"] = weekly
                state["last_check"] = now_str()
                save_state(state)

                want_pause = effective <= args.threshold
                want_resume = effective > args.threshold

                if want_pause and state["status"] == "RUNNING":
                    consecutive["pause"] += 1
                    consecutive["resume"] = 0
                    log(f"监测：5小时 {five}% / 每周 {weekly}%（暂停确认 {consecutive['pause']}/{args.confirm}）")
                    if consecutive["pause"] >= args.confirm:
                        consecutive["pause"] = 0
                        do_pause(w, state, controls, args.dry_run)
                elif want_resume and state["status"] == "PAUSED":
                    consecutive["resume"] += 1
                    consecutive["pause"] = 0
                    log(f"监测：5小时 {five}% / 每周 {weekly}%（继续确认 {consecutive['resume']}/{args.confirm}）")
                    if consecutive["resume"] >= args.confirm:
                        consecutive["resume"] = 0
                        do_resume(w, state, controls, args.dry_run)
                else:
                    consecutive["pause"] = 0
                    consecutive["resume"] = 0
                    log(f"监测：5小时 {five}% / 每周 {weekly}% | 状态 {state['status']}")
            except Exception as exc:
                log(f"轮询异常: {type(exc).__name__}: {exc}")
            time.sleep(args.interval)
    finally:
        PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
