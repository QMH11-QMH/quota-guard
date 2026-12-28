#!/usr/bin/env python3
"""ChatGPT / Codex 额度守护器 - 图形工作台。

数据：quota_reader.py 直连官方用量接口写快照与历史（不依赖桌面 UI，锁屏有效）；
动作：UI Automation 作用于 ChatGPT 桌面端，窗口不可见时排队待解锁补发。
视觉：透明玻璃文字 + 额度仪表盘 + 4 分类 17 套皮肤与 68 张壁纸，透明度独立可调。
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import winsound
from datetime import datetime
from pathlib import Path

import customtkinter as ctk
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

import quota_executor as qex
import quota_glass as qgl
import quota_guard as qg
import quota_sessions as qses
import quota_stats as qs
import quota_themes as qt

try:
    import pystray
except Exception:
    pystray = None
try:
    import win11toast
except Exception:
    win11toast = None

BASE_DIR = Path(__file__).resolve().parent
SNAP_FILE = qg.STATE_DIR / "snapshot.json"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def now_str():
    return datetime.now().strftime("%H:%M:%S")


def tag(widget, role):
    widget._qt_role = role
    return widget


def glass(parent, text, font=("Microsoft YaHei UI", 11), color_key="TEXT",
          anchor="w", wraplength=0, padx=0, pady=0, role="glass_text"):
    """统一创建真正透明的文字标签。"""
    T = current_T()
    w = tag(qgl.GlassLabel(parent, text=text, font=font,
                           text_color=T[color_key], anchor=anchor,
                           wraplength=wraplength, padx=padx, pady=pady,
                           bg=T["CARD"]), role)
    w._qt_color_key = color_key
    return w


APP_REF = [None]


def current_T():
    app = APP_REF[0]
    return app.T if app is not None else qt.get_theme(qt.load_theme_name())


def tray_image(pct, T, pause=10, warn=25):
    S = 64
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((1, 1, S - 1, S - 1), radius=14, fill=T["BG"],
                           outline=T["CARD_BORDER"], width=2)
    color = (T["DANGER"] if (pct is not None and pct <= pause)
             else T["WARN"] if (pct is not None and pct <= warn)
             else T["ACCENT"])
    ring = (6, 6, S - 6, S - 6)
    draw.arc(ring, start=135, end=405, fill=T["TRACK"], width=5)
    frac = 0 if pct is None else max(0.02, min(1.0, pct / 100.0))
    draw.arc(ring, start=135, end=135 + 270 * frac, fill=color, width=5)
    text = "--" if pct is None else str(int(pct))
    try:
        font = ImageFont.truetype("arialbd.ttf", 22)
    except Exception:
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    draw.text(((S - tw) / 2 - box[0], (S - th) / 2 - box[1] - 2),
              text, fill=T["TEXT"], font=font)
    return img


def toast_notify(title, body):
    def run():
        try:
            if win11toast is not None:
                win11toast.toast(title, body, duration="short")
            else:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass
    threading.Thread(target=run, daemon=True).start()


class QuotaGuardApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        APP_REF[0] = self
        self.theme_name, self.wall_index, self.card_opacity = qt.load_theme()
        self.T = qt.get_theme(self.theme_name)
        self._wall_refs = []
        self.wall_fitted = None
        self.wall_scene = None
        ctk.set_appearance_mode(self.T["appearance"])
        self.title("额度守护 · ChatGPT / Codex")
        ico = BASE_DIR / "quota_guard.ico"
        if ico.exists():
            self.iconbitmap(str(ico))
        self.geometry("820x780")
        self.minsize(720, 660)
        self.configure(fg_color=self.T["BG"])

        self.q = queue.Queue()
        self.running = threading.Event()
        self.running.set()
        self.threshold = 10
        self.warn_threshold = 25
        self.warn_fired = False
        self.interval = 10
        self.guard_state = "RUNNING"
        self.status_color_key = "OK"
        self.pending_resume = False
        self.last_limits = {"five": None, "weekly": None}
        self.worker = None
        self.run_id = 0
        self.tray = None
        self.quitting = False
        self.log_lines = []
        self._last_log_body = ""
        self.event_lines = []

        qg.log = lambda msg, state=None: self.add_log(str(msg))
        qg.STATE_DIR.mkdir(parents=True, exist_ok=True)
        saved = qg.load_state()
        self.guard_state = saved.get("status", "RUNNING")
        self.warn_fired = bool(saved.get("warn_fired", False))
        self.task_events = []
        self.session_rows = []
        self.session_map = {}
        self.executor = qex.Executor(
            on_log=lambda m: self.q.put(("log", "托管 · " + m)),
            on_event=lambda k, m: self.q.put(("task_event", f"[{k}] {m}")))

        self.reader = subprocess.Popen(
            [sys.executable, str(BASE_DIR / "quota_reader.py"),
             "--parent", str(os.getpid())],
            cwd=str(BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000
        )
        self.build_ui()
        self.after(200, lambda: (self.deiconify(), self.lift()))
        self.setup_tray()
        self.apply_theme(self.theme_name)
        self.after(150, lambda: self.tabs.set("  监测  "))
        self.add_log("界面已就绪，读数、预测、统计与通知均已启用（锁屏时仍可监测）")
        self.start_worker()
        self.after(120, self.drain_queue)
        self.after(300, self.refresh_sessions)
        self.after(400, self._push_tasks)
        self.after(350, self.refresh_wallpaper)
        self._wall_job = None
        self.bind("<Configure>", self._on_configure)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _on_configure(self, event):
        if event.widget is self:
            if self._wall_job:
                try:
                    self.after_cancel(self._wall_job)
                except Exception:
                    pass
            self._wall_job = self.after(320, self.refresh_wallpaper)

    # ---------- UI ----------
    def build_ui(self):
        T = self.T
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.bg_label = tk.Label(self, bd=0, highlightthickness=0)
        self.bg_label.place(x=0, y=0, relwidth=1, relheight=1)
        self.bg_label.lower()

        self.tabs = tag(ctk.CTkTabview(
            self, fg_color="transparent", segmented_button_fg_color=T["TAB_SEG"],
            segmented_button_selected_color=T["TAB_SEL"],
            segmented_button_unselected_color=T["TAB_UNSEL"],
            border_width=0,
            corner_radius=14,
            command=self._on_tab_changed
        ), "tabview")
        self.tabs._segmented_button.configure(border_width=0)
        self.tabs.grid(row=0, column=0, sticky="nsew", padx=16, pady=(14, 16))
        self.tab_main = self.tabs.add("  监测  ")
        self.tab_hist = self.tabs.add("  历史与统计  ")
        self.tab_task = self.tabs.add("  任务  ")
        self.tab_look = self.tabs.add("  外观  ")
        self.tab_log = self.tabs.add("  日志  ")
        for t in (self.tab_main, self.tab_hist, self.tab_task, self.tab_look, self.tab_log):
            t.grid_columnconfigure(0, weight=1)
            # 标签页本体透明，壁纸底图才能透出，避免玻璃文字出现色差方块
            t.configure(fg_color="transparent")
        self.tab_hist.grid_rowconfigure(2, weight=1)
        self.tab_task.grid_rowconfigure(4, weight=1)
        self.tab_look.grid_rowconfigure(3, weight=1)
        self.tab_log.grid_rowconfigure(1, weight=1)

        self.build_main_tab()
        self.build_hist_tab()
        self.build_task_tab()
        self.build_look_tab()
        self.build_log_tab()
        self.tabs.set("  监测  ")

    def build_main_tab(self):
        T = self.T
        p = self.tab_main

        # 顶部标题栏
        header = ctk.CTkFrame(p, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))
        header.grid_columnconfigure(0, weight=1)
        glass(header, "额度守护", ("Microsoft YaHei UI", 23, "bold"),
              "TEXT").grid(row=0, column=0, sticky="w")
        glass(header, "ChatGPT / Codex 共享额度 · 自动暂停与续跑",
              ("Microsoft YaHei UI", 11), "MUTED").grid(row=1, column=0, sticky="w", pady=(2, 0))

        head_right = ctk.CTkFrame(header, fg_color="transparent")
        head_right.grid(row=0, column=1, rowspan=2, sticky="e")
        self.theme_name_lbl = glass(head_right, self.theme_name,
                                    ("Microsoft YaHei UI", 10), "MUTED", anchor="e")
        self.theme_name_lbl.pack(side="left", padx=(0, 8), pady=10)
        tag(ctk.CTkButton(
            head_right, text="换肤", width=64, height=30, corner_radius=8,
            fg_color=T["TRACK"], hover_color=T["HOVER"], text_color=T["TEXT"],
            font=("Microsoft YaHei UI", 11), command=self.open_theme_gallery
        ), "ghost_btn").pack(side="left", padx=(0, 10), pady=10)

        self.status_badge = glass(head_right, "监测中",
                                  ("Microsoft YaHei UI", 12, "bold"), "OK", anchor="center",
                                  padx=12, pady=4, role="glass_badge")
        self.status_badge.pack(side="right", pady=10)

        # 原有两张额度卡片（保留）
        cards = ctk.CTkFrame(p, fg_color="transparent")
        cards.grid(row=1, column=0, sticky="ew", padx=8)
        cards.grid_columnconfigure((0, 1), weight=1)
        self.five_card = self.make_card(cards, "5 小时额度", "等待首次读取", 0, (0, 7))
        self.week_card = self.make_card(cards, "每周额度", "等待首次读取", 1, (7, 0))

        # 趋势卡片（含轻量速率指标；已移除圆环仪表盘）
        pred = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        pred.grid(row=2, column=0, sticky="ew", padx=8, pady=(8, 0))
        pred.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(pred, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 2))
        head.grid_columnconfigure(0, weight=1)
        glass(head, "消耗预测 · 近 60 分钟趋势",
              ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(row=0, column=0, sticky="w")
        legend = ctk.CTkFrame(head, fg_color="transparent")
        legend.grid(row=0, column=1, sticky="e")
        self.legend_warn = glass(legend, f"预警 {self.warn_threshold}%",
                                 ("Microsoft YaHei UI", 9), "WARN", padx=6)
        self.legend_warn.pack(side="left", padx=(0, 8))
        self.legend_stop = glass(legend, f"暂停 {self.threshold}%",
                                 ("Microsoft YaHei UI", 9), "DANGER", padx=6)
        self.legend_stop.pack(side="left")

        metrics = ctk.CTkFrame(pred, fg_color="transparent")
        metrics.grid(row=1, column=0, sticky="ew", padx=18, pady=(2, 4))
        metrics.grid_columnconfigure((0, 1, 2), weight=1)
        for col, label, key in ((0, "消耗速率", "ACCENT2"),
                                (1, "预计触达暂停线", "TEXT"),
                                (2, "预警 / 暂停", "WARN")):
            glass(metrics, label, ("Microsoft YaHei UI", 9), "MUTED").grid(
                row=0, column=col, sticky="w")
        self.rate_big = glass(metrics, "等待数据", ("Segoe UI", 14, "bold"), "ACCENT2")
        self.rate_big.grid(row=1, column=0, sticky="w", pady=(2, 6))
        self.eta_big = glass(metrics, "计算中...", ("Microsoft YaHei UI", 12, "bold"), "TEXT")
        self.eta_big.grid(row=1, column=1, sticky="w", pady=(2, 6))
        self.gauge_lines = glass(metrics, f"{self.warn_threshold}% / {self.threshold}%",
                                 ("Microsoft YaHei UI", 12, "bold"), "WARN")
        self.gauge_lines.grid(row=1, column=2, sticky="w", pady=(2, 6))

        self.trend = tag(ctk.CTkCanvas(pred, height=94, bg=T["CARD"],
                                       highlightthickness=0, bd=0), "canvas")
        self.trend.grid(row=2, column=0, sticky="ew", padx=16, pady=(2, 12))
        self.trend.bind("<Configure>", lambda e: self.draw_trend())

        # 控制卡片（阈值与操作，不含透明度）
        ctrl = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        ctrl.grid(row=3, column=0, sticky="ew", padx=8, pady=(8, 0))
        ctrl.grid_columnconfigure(0, weight=1)
        warn_row = ctk.CTkFrame(ctrl, fg_color="transparent")
        warn_row.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 2))
        warn_row.grid_columnconfigure(1, weight=1)
        glass(warn_row, "提前预警", ("Microsoft YaHei UI", 11, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w")
        self.warn_label = glass(warn_row, f"≤ {self.warn_threshold}% 提醒收尾",
                                ("Microsoft YaHei UI", 11, "bold"), "WARN", anchor="e")
        self.warn_label.grid(row=0, column=1, sticky="e")
        self.warn_slider = tag(ctk.CTkSlider(
            warn_row, from_=15, to=60, number_of_steps=45,
            progress_color=T["WARN"], fg_color=T["TRACK"], button_color=T["WARN"],
            button_hover_color=T["WARN"], command=self.on_warn_slider
        ), "slider_warn")
        self.warn_slider.set(self.warn_threshold)
        self.warn_slider.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        pause_row = ctk.CTkFrame(ctrl, fg_color="transparent")
        pause_row.grid(row=1, column=0, sticky="ew", padx=18, pady=(6, 2))
        pause_row.grid_columnconfigure(1, weight=1)
        glass(pause_row, "暂停阈值", ("Microsoft YaHei UI", 11, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w")
        self.threshold_label = glass(
            pause_row, f"≤ {self.threshold}% 暂停  /  > {self.threshold}% 继续",
            ("Microsoft YaHei UI", 11, "bold"), "ACCENT2", anchor="e")
        self.threshold_label.grid(row=0, column=1, sticky="e")
        self.slider = tag(ctk.CTkSlider(
            pause_row, from_=2, to=40, number_of_steps=38,
            progress_color=T["ACCENT"], fg_color=T["TRACK"],
            button_color=T["ACCENT2"], button_hover_color=T["ACCENT"],
            command=self.on_slider
        ), "slider_pause")
        self.slider.set(self.threshold)
        self.slider.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 8))

        btn_row = ctk.CTkFrame(ctrl, fg_color="transparent")
        btn_row.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        btn_row.grid_columnconfigure((0, 1, 2, 3), weight=1)
        self.toggle_btn = tag(ctk.CTkButton(
            btn_row, text="停止监测", fg_color=T["ACCENT"], hover_color=T["ACCENT_HOVER"],
            text_color="#FFFFFF", corner_radius=10, height=36,
            font=("Microsoft YaHei UI", 12, "bold"), command=self.toggle_monitor
        ), "primary_btn")
        self.toggle_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        for col, text, cmd in ((1, "立即检查", self.check_now),
                               (2, "手动继续", self.manual_resume),
                               (3, "隐藏到托盘", self.on_close)):
            tag(ctk.CTkButton(btn_row, text=text, fg_color=T["TRACK"],
                              hover_color=T["HOVER"], text_color=T["TEXT"],
                              corner_radius=10, height=36,
                              font=("Microsoft YaHei UI", 12), command=cmd),
                "ghost_btn").grid(row=0, column=col, sticky="ew",
                                  padx=(5, 0) if col == 3 else 5)

        glass(p, "锁屏说明：额度监测、预测、预警与通知使用本地凭据，锁屏时持续有效；暂停/续跑桌面端任务需窗口可见。",
              ("Microsoft YaHei UI", 9), "MUTED", wraplength=740).grid(
            row=4, column=0, sticky="w", padx=12, pady=(6, 6))

    def build_log_tab(self):
        """独立日志页：自动跟底、滚轮翻页、一键清空。"""
        T = self.T
        p = self.tab_log
        head = ctk.CTkFrame(p, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=(14, 8))
        head.grid_columnconfigure(0, weight=1)
        glass(head, "运行日志", ("Microsoft YaHei UI", 15, "bold"),
              "TEXT").grid(row=0, column=0, sticky="w")
        glass(head, "新日志自动滚到底部 · 向上滚动可回看历史",
              ("Microsoft YaHei UI", 9), "MUTED").grid(row=1, column=0, sticky="w", pady=(2, 0))
        ops = ctk.CTkFrame(head, fg_color="transparent")
        ops.grid(row=0, column=1, rowspan=2, sticky="e")
        for label, cmd in (("清空日志", self.clear_logs), ("导出日志", self.export_logs)):
            tag(ctk.CTkButton(ops, text=label, width=82, height=30,
                              corner_radius=8, fg_color=T["TRACK"],
                              hover_color=T["HOVER"], text_color=T["TEXT"],
                              font=("Microsoft YaHei UI", 11), command=cmd),
                "ghost_btn").pack(side="left", padx=(0, 6))

        log_frame = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                     border_width=1, border_color=T["CARD_BORDER"]), "card")
        log_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(0, weight=1)
        self.log_box = tag(qgl.ScrollGlassLog(log_frame, font=("Consolas", 10),
                                              text_color=T["TEXT"], line_height=18,
                                              bg=T["CARD"]), "glass_logview")
        self.log_box.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)

    def build_hist_tab(self):
        T = self.T
        p = self.tab_hist
        overview = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                    border_width=1, border_color=T["CARD_BORDER"]), "card")
        overview.grid(row=0, column=0, sticky="ew", padx=8, pady=(14, 12))
        overview.grid_columnconfigure((0, 1, 2), weight=1)
        self.stat_today = self.make_stat(overview, "今日消耗", "--%", 0)
        self.stat_pauses = self.make_stat(overview, "累计暂停", "0 次", 1)
        self.stat_resumes = self.make_stat(overview, "累计续跑", "0 次", 2)

        bars = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        bars.grid(row=1, column=0, sticky="ew", padx=8)
        bars.grid_columnconfigure(0, weight=1)
        glass(bars, "近 7 天每日消耗（百分点）",
              ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=18, pady=(12, 4))
        self.bar_canvas = tag(ctk.CTkCanvas(bars, height=150, bg=T["CARD"],
                                            highlightthickness=0, bd=0), "canvas")
        self.bar_canvas.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))
        self.bar_canvas.bind("<Configure>", lambda e: self.draw_bars())

        ev_frame = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                    border_width=1, border_color=T["CARD_BORDER"]), "card")
        ev_frame.grid(row=2, column=0, sticky="nsew", padx=8, pady=(12, 8))
        ev_frame.grid_columnconfigure(0, weight=1)
        ev_frame.grid_rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(ev_frame, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        bar.grid_columnconfigure(0, weight=1)
        glass(bar, "最近事件", ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w")
        tag(ctk.CTkButton(bar, text="导出 CSV", width=96, height=28, fg_color=T["TRACK"],
                          hover_color=T["HOVER"], text_color=T["TEXT"], corner_radius=8,
                          font=("Microsoft YaHei UI", 11), command=self.export_csv),
            "ghost_btn").grid(row=0, column=1, sticky="e")
        self.event_box = tag(qgl.ScrollGlassLog(ev_frame, font=("Consolas", 10),
                                                text_color=T["TEXT"], line_height=18,
                                                bg=T["CARD"]), "glass_logview")
        self.event_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))

    def build_task_tab(self):
        """托管任务页：任务登记、队列状态、实时执行事件。"""
        T = self.T
        p = self.tab_task

        head = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=(4, 10))
        head.grid_columnconfigure(0, weight=1)
        glass(head, "托管任务 · 真暂停 / 真续跑",
              ("Microsoft YaHei UI", 14, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=14, pady=(8, 2))
        glass(head, "额度触线终止进程（零额度损耗），恢复后同会话续跑；不依赖桌面 UI，锁屏有效。",
              ("Microsoft YaHei UI", 10), "MUTED", wraplength=700).grid(
            row=1, column=0, sticky="w", padx=14, pady=(0, 8))
        self.task_status = glass(head, "等待任务", ("Microsoft YaHei UI", 11, "bold"), "ACCENT2")
        self.task_status.grid(row=0, column=1, sticky="e", padx=14, pady=(8, 2))

        sess_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                     border_width=1, border_color=T["CARD_BORDER"]), "card")
        sess_card.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 10))
        sess_card.grid_columnconfigure(0, weight=1)
        glass(sess_card, "直接托管 GPT / Codex 聊天",
              ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=14, pady=(10, 2))
        glass(sess_card, "选一个聊天一键交给守护器：额度触线真暂停，恢复后从原会话续跑。",
              ("Microsoft YaHei UI", 10), "MUTED", wraplength=700).grid(
            row=1, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 4))
        self.session_combo = tag(ctk.CTkComboBox(
            sess_card, width=460, height=30, corner_radius=8,
            fg_color=T["INNER"], border_color=T["CARD_BORDER"],
            text_color=T["TEXT"], button_color=T["TRACK"],
            button_hover_color=T["HOVER"], dropdown_fg_color=T["INNER"],
            dropdown_text_color=T["TEXT"], dropdown_hover_color=T["HOVER"],
            font=("Microsoft YaHei UI", 10), dropdown_font=("Microsoft YaHei UI", 10),
            values=["正在读取聊天列表…"], state="readonly"), "combo")
        self.session_combo.grid(row=2, column=0, sticky="ew", padx=(14, 6), pady=(0, 8))
        tag(ctk.CTkButton(sess_card, text="刷新", width=64, height=30,
                          corner_radius=8, command=self.refresh_sessions), "ghost_btn").grid(
            row=2, column=1, padx=4, pady=(0, 8))
        tag(ctk.CTkButton(sess_card, text="托管此聊天", width=110, height=30,
                          corner_radius=8, command=self.on_host_session), "primary_btn").grid(
            row=2, column=2, padx=(4, 14), pady=(0, 8))
        hint_row = ctk.CTkFrame(sess_card, fg_color="transparent")
        hint_row.grid(row=3, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 8))
        hint_row.grid_columnconfigure(0, weight=1)
        glass(hint_row, "提示：托管后请勿在 Codex 桌面端同时运行同一聊天，以免写入冲突。",
              ("Microsoft YaHei UI", 9), "MUTED").grid(row=0, column=0, sticky="w")
        self.form_toggle = tag(ctk.CTkButton(
            hint_row, text="展开手写表单 ▾", width=110, height=24, corner_radius=6,
            fg_color=T["TRACK"], hover_color=T["HOVER"], text_color=T["TEXT"],
            font=("Microsoft YaHei UI", 9), command=self.toggle_manual_form
        ), "ghost_btn")
        self.form_toggle.grid(row=0, column=1, sticky="e")
        self.manual_form_open = False

        form = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        form.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 10))
        form.grid_remove()
        form.grid_columnconfigure(1, weight=1)
        glass(form, "新建任务", ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 6))
        glass(form, "名称", ("Microsoft YaHei UI", 10), "MUTED").grid(
            row=1, column=0, sticky="w", padx=14, pady=4)
        self.task_name = tag(ctk.CTkEntry(form, height=30, fg_color=T["INNER"],
                                          border_color=T["CARD_BORDER"],
                                          text_color=T["TEXT"], corner_radius=8), "entry")
        self.task_name.grid(row=1, column=1, sticky="ew", padx=(6, 14), pady=4)
        glass(form, "步骤（每行一步）", ("Microsoft YaHei UI", 10), "MUTED").grid(
            row=2, column=0, sticky="nw", padx=14, pady=4)
        self.task_steps = tag(ctk.CTkTextbox(form, height=52, fg_color=T["INNER"],
                                             border_color=T["CARD_BORDER"],
                                             text_color=T["TEXT"], corner_radius=8), "textbox")
        self.task_steps.grid(row=2, column=1, sticky="ew", padx=(6, 14), pady=4)
        glass(form, "工作目录", ("Microsoft YaHei UI", 10), "MUTED").grid(
            row=3, column=0, sticky="w", padx=14, pady=4)
        self.task_cwd = tag(ctk.CTkEntry(form, height=30, fg_color=T["INNER"],
                                         border_color=T["CARD_BORDER"],
                                         text_color=T["TEXT"], corner_radius=8), "entry")
        self.task_cwd.insert(0, str(BASE_DIR))
        self.task_cwd.grid(row=3, column=1, sticky="ew", padx=(6, 14), pady=4)
        btns = ctk.CTkFrame(form, fg_color="transparent")
        btns.grid(row=4, column=0, columnspan=2, sticky="e", padx=12, pady=(4, 10))
        for label, cmd, role in (("加入队列", self.on_add_task, "primary_btn"),
                                 ("启动 / 继续", self.on_start_task, "ghost_btn"),
                                 ("暂停当前", self.on_pause_task, "ghost_btn")):
            tag(ctk.CTkButton(btns, text=label, width=100, height=30,
                              corner_radius=8, command=cmd), role).pack(side="left", padx=4)

        queue_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                      border_width=1, border_color=T["CARD_BORDER"]), "card")
        queue_card.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 10))
        queue_card.grid_columnconfigure(0, weight=1)
        glass(queue_card, "任务队列", ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 4))
        self.task_rows = ctk.CTkFrame(queue_card, fg_color="transparent", height=20)
        self.task_rows.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.task_rows.grid_columnconfigure(0, weight=1)

        log_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                    border_width=1, border_color=T["CARD_BORDER"]), "card")
        log_card.grid(row=4, column=0, sticky="nsew", padx=8, pady=(0, 8))
        log_card.grid_rowconfigure(1, weight=1)
        log_card.grid_columnconfigure(0, weight=1)
        glass(log_card, "执行事件", ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 4))
        self.task_log = tag(qgl.ScrollGlassLog(log_card, font=("Consolas", 10),
                                               text_color=T["TEXT"], line_height=18,
                                               bg=T["CARD"], height=130), "glass_logview")
        self.task_log.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

    def toggle_manual_form(self):
        """折叠/展开手写任务表单，保持任务页默认紧凑。"""
        self.manual_form_open = not self.manual_form_open
        form = self.task_name.master
        if self.manual_form_open:
            form.grid()
            self.form_toggle.configure(text="收起手写表单 ▴")
        else:
            form.grid_remove()
            self.form_toggle.configure(text="展开手写表单 ▾")
        self.update_idletasks()
        self._patch_missing_glass()

    # ---------- 托管任务 ----------
    def refresh_task_list(self, tasks):
        if not hasattr(self, "task_rows"):
            return
        for w in self.task_rows.winfo_children():
            w.destroy()
        T = self.T
        if not tasks:
            glass(self.task_rows, "暂无托管任务。填写上方表单并「加入队列」即可。",
                  ("Microsoft YaHei UI", 10), "MUTED").grid(
                row=0, column=0, sticky="w", padx=14, pady=10)
        for i, t in enumerate(tasks):
            st = t.get("status", "QUEUED")
            col = {"RUNNING": "OK", "DONE": "ACCENT2", "FAILED": "DANGER",
                   "PAUSED": "WARN", "WAITING": "WARN"}.get(st, "MUTED")
            row = tag(ctk.CTkFrame(self.task_rows, fg_color=T["CARD"], corner_radius=10,
                                   border_width=1, border_color=T["CARD_BORDER"]), "card")
            row._qt_frosted = True
            row.grid(row=i, column=0, sticky="ew", padx=10, pady=5)
            row.grid_columnconfigure(0, weight=1)
            glass(row, f"{t['name']}   ·   {st}   ·   {t['step_index']}/{len(t['steps'])} 步",
                  ("Microsoft YaHei UI", 11, "bold"), col).grid(
                row=0, column=0, sticky="w", padx=12, pady=(8, 0))
            tid = (t.get("thread_id") or "—")[:13]
            hint = t.get("pause_reason") or t.get("last_error") or ""
            last = (t.get("last_message") or "（无输出）").replace("\n", " ")[:80]
            detail = (f"⚠ {hint[:110]}" if hint and st in ("WAITING", "FAILED")
                      else f"会话 {tid}   ·   {last}")
            glass(row, detail, ("Microsoft YaHei UI", 9), "MUTED", wraplength=520).grid(
                row=1, column=0, sticky="w", padx=12, pady=(2, 8))
            ops = ctk.CTkFrame(row, fg_color="transparent")
            ops.grid(row=0, column=1, rowspan=2, sticky="e", padx=10)
            buttons = [("运行", lambda x=t["id"]: self.exec_start(x))]
            if t.get("mode") == "session":
                buttons.append(("新会话", lambda x=t["id"]: self.exec_detach(x)))
            buttons += [("暂停", lambda x=t["id"]: self.exec_pause(x)),
                        ("删除", lambda x=t["id"]: self.exec_remove(x))]
            for label, fn in buttons:
                tag(ctk.CTkButton(ops, text=label, width=52, height=26,
                                  corner_radius=7, command=fn), "ghost_btn").pack(
                    side="left", padx=3)
        counts = {}
        for t in tasks:
            counts[t.get("status")] = counts.get(t.get("status"), 0) + 1
        run = counts.get("RUNNING", 0)
        paused = counts.get("PAUSED", 0) + counts.get("WAITING", 0)
        self.task_status.configure(text=(f"执行中 {run} · 等待/暂停 {paused}"
                                         if tasks else "等待任务"))
        try:
            self.apply_to(self.task_rows, T)
            self.after(60, self._patch_missing_glass)
        except Exception:
            pass

    # ---------- 直接托管已有聊天 ----------
    def refresh_sessions(self):
        def work():
            try:
                rows = qses.list_sessions(80)
            except Exception as exc:
                self.q.put(("log", f"读取 Codex 聊天列表失败：{exc}"))
                return
            self.q.put(("sessions", rows))
        threading.Thread(target=work, daemon=True).start()

    def apply_sessions(self, rows):
        self.session_rows = rows or []
        labels = []
        self.session_map = {}
        for r in self.session_rows:
            label = qses.display_label(r)
            labels.append(label)
            self.session_map[label] = r
        if not labels:
            labels = ["未找到本机 Codex 聊天"]
        try:
            cur = self.session_combo.get()
            self.session_combo.configure(values=labels)
            if cur in labels:
                self.session_combo.set(cur)
            else:
                self.session_combo.set(labels[0])
        except Exception:
            pass

    def on_host_session(self):
        label = self.session_combo.get()
        row = self.session_map.get(label)
        if row is None:
            self.add_log("请先在下拉框选择一个 Codex 聊天")
            return
        tid, err = self.executor.add_session_task(row["id"], name=row.get("name"))
        if err:
            self.add_log(err)
            return
        self._push_tasks()
        if self._quota_ok():
            ok, err = self.executor.start(tid)
            if err:
                self.add_log(err)
            else:
                self.add_log(f"已接管聊天「{row.get('name')}」，开始托管执行")
        else:
            self.add_log(f"额度 ≤ {self.threshold}%，聊天已登记排队；额度恢复后自动从原会话续跑")

    def _push_tasks(self):
        self.q.put(("tasks", self.executor.list_tasks()))

    def on_add_task(self):
        name = self.task_name.get().strip()
        steps = self.task_steps.get("1.0", "end").strip()
        cwd = self.task_cwd.get().strip() or str(BASE_DIR)
        tid, err = self.executor.add_task(name, steps, cwd)
        if err:
            self.add_log(err)
            return
        self.task_name.delete(0, "end")
        self.task_steps.delete("1.0", "end")
        self._push_tasks()

    def _quota_ok(self):
        vals = [v for v in (self.last_limits.get("five"), self.last_limits.get("weekly"))
                if isinstance(v, (int, float))]
        return not vals or min(vals) > self.threshold

    def on_start_task(self):
        if not self._quota_ok():
            self.add_log(f"额度 ≤ {self.threshold}%，任务已排队；额度恢复后自动从断点开始")
            self._push_tasks()
            return
        ok, err = self.executor.start()
        if err:
            self.add_log(err)
        self._push_tasks()

    def on_pause_task(self):
        self.executor.pause()
        self._push_tasks()

    def exec_start(self, tid):
        if not self._quota_ok():
            self.add_log(f"额度 ≤ {self.threshold}%，任务已排队；额度恢复后自动从断点开始")
            self._push_tasks()
            return
        ok, err = self.executor.start(tid)
        if err:
            self.add_log(err)
        self._push_tasks()

    def exec_detach(self, tid):
        prompt, err = self.executor.detach_session(tid)
        if err:
            self.add_log(err)
            self._push_tasks()
            return
        self.add_log("已改为独立新会话执行，绕开桌面端占用；正在启动")
        if not self._quota_ok():
            self.add_log(f"额度 ≤ {self.threshold}%，已排队，额度恢复后自动开始")
            self._push_tasks()
            return
        ok, err = self.executor.start(tid)
        if err:
            self.add_log(err)
        self._push_tasks()

    def exec_pause(self, tid):
        self.executor.pause(tid)
        self._push_tasks()

    def exec_remove(self, tid):
        self.executor.remove_task(tid)
        self._push_tasks()

    def build_look_tab(self):
        """外观页：皮肤库入口 + 壁纸选择 + 独立的面板透明度控制。"""
        T = self.T
        p = self.tab_look

        intro = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                 border_width=1, border_color=T["CARD_BORDER"]), "card")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=(14, 12))
        intro.grid_columnconfigure(0, weight=1)
        glass(intro, "当前皮肤", ("Microsoft YaHei UI", 11), "MUTED").grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 2))
        self.look_theme_name = glass(intro, self.theme_name,
                                     ("Microsoft YaHei UI", 20, "bold"), "TEXT")
        self.look_theme_name.grid(row=1, column=0, sticky="w", padx=18)
        self.look_theme_desc = glass(intro, qt.get_theme(self.theme_name)["desc"],
                                     ("Microsoft YaHei UI", 10), "MUTED")
        self.look_theme_desc.grid(row=2, column=0, sticky="w", padx=18, pady=(2, 12))
        tag(ctk.CTkButton(intro, text="打开皮肤库", width=120, height=32,
                          fg_color=T["ACCENT"], hover_color=T["ACCENT_HOVER"],
                          text_color="#FFFFFF", corner_radius=9,
                          font=("Microsoft YaHei UI", 11, "bold"),
                          command=self.open_theme_gallery), "primary_btn").grid(
            row=1, column=1, rowspan=2, sticky="e", padx=18)

        # 壁纸选择
        wp_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                   border_width=1, border_color=T["CARD_BORDER"]), "card")
        wp_card.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))
        wp_card.grid_columnconfigure(0, weight=1)
        glass(wp_card, "当前皮肤壁纸 · 4 张可选",
              ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=18, pady=(12, 8))
        self.wp_thumbs = ctk.CTkFrame(wp_card, fg_color="transparent")
        self.wp_thumbs.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))
        self.render_wallpaper_choices()

        # 透明度（与阈值完全独立）
        op_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                   border_width=1, border_color=T["CARD_BORDER"]), "card")
        op_card.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 12))
        op_card.grid_columnconfigure(1, weight=1)
        glass(op_card, "面板透明度", ("Microsoft YaHei UI", 12, "bold"), "TEXT").grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 2))
        self.opacity_label = glass(op_card, f"{int(round(self.card_opacity * 100))}%",
                                   ("Microsoft YaHei UI", 12, "bold"), "ACCENT2", anchor="e")
        self.opacity_label.grid(row=0, column=1, sticky="e", padx=18, pady=(14, 2))
        self.opacity_slider = tag(ctk.CTkSlider(
            op_card, from_=0, to=90, number_of_steps=90,
            progress_color=T["ACCENT"], fg_color=T["TRACK"],
            button_color=T["ACCENT2"], button_hover_color=T["ACCENT"],
            command=self.on_opacity_slider
        ), "slider_pause")
        self.opacity_slider.set(self.card_opacity * 100)
        self.opacity_slider.grid(row=1, column=0, columnspan=2, sticky="ew",
                                 padx=18, pady=(6, 6))
        glass(op_card, "控制所有功能卡片的磨砂不透明度：调低更能看见壁纸，调高文字对比度更好。",
              ("Microsoft YaHei UI", 10), "MUTED", wraplength=720).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=18, pady=(0, 14))

        # 配色预览
        sw_card = tag(ctk.CTkFrame(p, fg_color=T["CARD"], corner_radius=16,
                                   border_width=1, border_color=T["CARD_BORDER"]), "card")
        sw_card.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 8))
        glass(sw_card, "当前皮肤配色", ("Microsoft YaHei UI", 11, "bold"),
              "TEXT").grid(row=0, column=0, sticky="w", padx=18, pady=(12, 6))
        sw_row = ctk.CTkFrame(sw_card, fg_color="transparent")
        sw_row.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))
        self.swatch_frames = []
        for key in ("BG", "CARD", "ACCENT", "ACCENT2", "WARN", "DANGER", "OK"):
            f = ctk.CTkFrame(sw_row, width=52, height=38, fg_color=T[key],
                             corner_radius=8, border_width=0)
            f.pack(side="left", padx=(0, 8))
            self.swatch_frames.append((f, key))

    def render_wallpaper_choices(self):
        for w in self.wp_thumbs.winfo_children():
            w.destroy()
        self._wp_photos = []
        T = self.T
        for vi, wp in enumerate(qt.wallpaper_list(self.theme_name)):
            if not Path(wp).exists():
                continue
            im = Image.open(wp).convert("RGB").resize((152, 86), Image.LANCZOS)
            photo = ImageTk.PhotoImage(im)
            self._wp_photos.append(photo)
            chosen = vi == self.wall_index
            lbl = tk.Label(self.wp_thumbs, image=photo, bd=0, cursor="hand2",
                           highlightthickness=3 if chosen else 0,
                           highlightbackground=T["ACCENT"],
                           highlightcolor=T["ACCENT"])
            lbl.pack(side="left", padx=(0, 10))
            lbl.bind("<Button-1>", lambda e, v=vi: self.set_wallpaper(v))

    def make_card(self, parent, title, hint, column, padx):
        """原有额度卡片：大数字 + 进度条 + 重置倒计时（非透明控件，保留原样式）。"""
        T = self.T
        card = tag(ctk.CTkFrame(parent, fg_color=T["CARD"], corner_radius=16,
                                border_width=1, border_color=T["CARD_BORDER"]), "card")
        card.grid(row=0, column=column, sticky="nsew", padx=padx)
        card.grid_columnconfigure(0, weight=1)
        title_lbl = glass(card, title, ("Microsoft YaHei UI", 12, "bold"), "MUTED")
        title_lbl.grid(row=0, column=0, sticky="w", padx=18, pady=(16, 2))
        value = glass(card, "--%", ("Segoe UI", 34, "bold"), "TEXT")
        value.grid(row=1, column=0, sticky="w", padx=18, pady=(0, 4))
        bar = tag(ctk.CTkProgressBar(card, height=10, corner_radius=5,
                                     fg_color=T["TRACK"], progress_color=T["ACCENT"]), "progress")
        bar.set(0)
        bar.grid(row=2, column=0, sticky="ew", padx=18, pady=(4, 8))
        hint_lbl = glass(card, hint, ("Microsoft YaHei UI", 10), "MUTED")
        hint_lbl.grid(row=3, column=0, sticky="w", padx=18, pady=(0, 16))
        return {"root": card, "value": value, "bar": bar, "hint": hint_lbl}

    def make_stat(self, parent, title, value, col):
        T = self.T
        box = tag(ctk.CTkFrame(parent, fg_color=T["CARD"], corner_radius=12,
                               border_width=1, border_color=T["CARD_BORDER"]), "card")
        box.grid(row=0, column=col, sticky="nsew",
                 padx=(0 if col == 0 else 6, 0 if col == 2 else 6), pady=14)
        glass(box, title, ("Microsoft YaHei UI", 11), "MUTED").pack(
            anchor="w", padx=14, pady=(12, 4))
        lbl = glass(box, value, ("Segoe UI", 24, "bold"), "TEXT")
        lbl.pack(anchor="w", padx=14, pady=(0, 12))
        return lbl

    # ---------- Wallpaper ----------
    def fit_wallpaper(self, path, w, h):
        img = Image.open(path).convert("RGB")
        iw, ih = img.size
        scale = max(w / iw, h / ih)
        nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
        img = img.resize((nw, nh), Image.LANCZOS)
        x, y = max(0, (nw - w) // 2), max(0, (nh - h) // 2)
        return img.crop((x, y, x + w, y + h))

    def _wall_crop(self, widget, cw, ch, source=None, refs=None, store=True):
        """从整窗预合成的渐变底图按屏幕坐标裁剪，保证每个控件与背景严丝合缝。"""
        src = source or self.wall_scene or self.wall_frosted or self.wall_fitted
        x = max(0, min(widget.winfo_rootx() - self.winfo_rootx(), src.width - 1))
        y = max(0, min(widget.winfo_rooty() - self.winfo_rooty(), src.height - 1))
        crop = src.crop((x, y, min(x + cw, src.width), min(y + ch, src.height)))
        if crop.size != (cw, ch):
            crop = crop.resize((cw, ch), Image.BILINEAR)
        photo = ImageTk.PhotoImage(crop)
        if store:
            (refs if refs is not None else self._wall_refs).append(photo)
        return photo

    def _iter_widgets(self, widget):
        for child in widget.winfo_children():
            yield child
            yield from self._iter_widgets(child)

    def _compose_scene(self, fitted, card_col):
        """整窗只保留一张底图：壁纸 + 羽化的卡片/文字暗区，明暗自然渐变过渡。"""
        W, H = fitted.size
        solid = Image.new("RGB", (W, H), card_col)
        veil = int(255 * max(0.16, min(0.52, self.card_opacity * 0.40)))
        strength = int(255 * max(0.52, min(0.94, self.card_opacity)))
        cards = Image.new("L", (W, H), 0)
        texts = Image.new("L", (W, H), 0)
        dc, dt = ImageDraw.Draw(cards), ImageDraw.Draw(texts)

        def put(widget, draw, pad, radius, value):
            try:
                if not widget.winfo_ismapped():
                    return
                cw, ch = widget.winfo_width(), widget.winfo_height()
                if cw < 6 or ch < 6:
                    return
                x = widget.winfo_rootx() - self.winfo_rootx()
                y = widget.winfo_rooty() - self.winfo_rooty()
                draw.rounded_rectangle((x - pad, y - pad, x + cw + pad, y + ch + pad),
                                       radius=radius + pad, fill=value)
            except Exception:
                pass

        for child in self._iter_widgets(self):
            role = getattr(child, "_qt_role", None)
            if role in ("card", "inner_border"):
                put(child, dc, 2, 16, strength)
            elif role in ("glass_text", "glass_log", "glass_logview",
                          "glass_gauge", "glass_badge"):
                # 文字底下给一圈柔和暗晕，边缘高斯羽化，不再有"文本框"硬边
                put(child, dt, 9, 6, int(strength * 0.92))
        cards = cards.filter(ImageFilter.GaussianBlur(22))
        texts = texts.filter(ImageFilter.GaussianBlur(13))
        mask = ImageChops.lighter(Image.new("L", (W, H), veil),
                                  ImageChops.lighter(cards, texts))
        return Image.composite(solid, fitted, mask)

    def _canvas_wall_bg(self, canvas):
        """给趋势/柱状图画布铺同一张渐变底图切片，消除纯色白块。"""
        if self.wall_scene is None:
            return
        cw, ch = canvas.winfo_width(), canvas.winfo_height()
        if cw <= 4 or ch <= 4:
            return
        photo = self._wall_crop(canvas, cw, ch, self.wall_scene, store=False)
        canvas._wall_bg_photo = photo
        img_id = canvas.create_image(0, 0, anchor="nw", image=photo)
        canvas.tag_lower(img_id)

    def refresh_wallpaper(self):
        try:
            if getattr(self, "_wall_job", None):
                try:
                    self.after_cancel(self._wall_job)
                except Exception:
                    pass
                self._wall_job = None
            self.update_idletasks()
            w, h = max(1, self.winfo_width()), max(1, self.winfo_height())
            path = qt.wallpaper_path(self.theme_name, self.wall_index)
            if not path or not Path(path).exists():
                return
            self.wall_fitted = self.fit_wallpaper(path, w, h)
            T = self.T
            card_col = tuple(int(T["CARD"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
            solid = Image.new("RGB", self.wall_fitted.size, card_col)
            self.wall_frosted = Image.blend(self.wall_fitted, solid, self.card_opacity)
            self.wall_tab = Image.blend(self.wall_fitted, solid, 0.06)
            self.wall_scene = self._compose_scene(self.wall_fitted, card_col)
            # 先收集新图引用，全部绘制完再替换，避免旧 PhotoImage 提前回收导致白条
            new_refs = [ImageTk.PhotoImage(self.wall_scene)]
            self.bg_label.configure(image=new_refs[0])
            # 所有 CTk 容器画布与玻璃文字统一贴同一张底图切片，硬边彻底消失
            self._paint_frames(new_refs)
            self._paint_glass(self, card_col, self.card_opacity, new_refs)
            self._canvas_wall_bg(self.trend)
            self._canvas_wall_bg(self.bar_canvas)
            self._wall_refs = new_refs
            # 只补绘尚未就绪的控件，不做全量二次重绘
            self.after(140, self._patch_missing_glass)
        except Exception as exc:
            (qg.STATE_DIR / "wall_err.txt").write_text(
                f"{type(exc).__name__}: {exc}", encoding="utf-8")

    def _paint_canvas_wall(self, child, src=None, refs=None, store=True):
        """容器画布铺对应位置的渐变底图，并隐藏 CTk 自带的纯色圆角内填充。"""
        try:
            cw, ch = child.winfo_width(), child.winfo_height()
            if cw <= 10 or ch <= 10 or self.wall_scene is None:
                return
            canvas = getattr(child, "_canvas", None)
            if canvas is None:
                return
            photo = self._wall_crop(child, cw, ch, src or self.wall_scene, refs, store)
            # CTk 的 inner_parts / border_parts 都是整块纯色填充，必须一起隐藏
            try:
                canvas.itemconfigure("inner_parts", state="hidden")
                canvas.itemconfigure("border_parts", state="hidden")
                canvas.delete("wall_border")
            except Exception:
                pass
            old = getattr(child, "_wall_canvas_img", None)
            if old is not None:
                try:
                    canvas.delete(old)
                except Exception:
                    pass
            img_id = canvas.create_image(0, 0, anchor="nw", image=photo)
            canvas.tag_lower(img_id)
            if getattr(child, "_qt_role", None) in ("card", "inner_border"):
                self._round_outline(canvas, cw, ch, 16, self.T["CARD_BORDER"])
            child._wall_canvas_img = img_id
            child._wall_photo = photo
            if not getattr(child, "_wall_bind_done", False):
                child.bind("<Configure>",
                           lambda e, w=child: self._on_frame_configure(w), add="+")
                child._wall_bind_done = True
        except Exception:
            pass

    @staticmethod
    def _round_outline(canvas, w, h, r, color):
        """用细圆弧+直线画圆角描边，替代 CTk 整块填充边框。"""
        r = max(2, min(r, w // 2, h // 2))
        kw = dict(style="arc", outline=color, width=1, tags=("wall_border",))
        canvas.create_arc(0, 0, 2 * r, 2 * r, start=90, extent=90, **kw)
        canvas.create_arc(w - 2 * r, 0, w, 2 * r, start=0, extent=90, **kw)
        canvas.create_arc(w - 2 * r, h - 2 * r, w, h, start=270, extent=90, **kw)
        canvas.create_arc(0, h - 2 * r, 2 * r, h, start=180, extent=90, **kw)
        for x1, y1, x2, y2 in ((r, 0, w - r, 0), (w, r, w, h - r),
                              (w - r, h, r, h), (0, h - r, 0, r)):
            canvas.create_line(x1, y1, x2, y2, fill=color, width=1,
                               tags=("wall_border",))

    def _on_frame_configure(self, widget):
        try:
            self.after_idle(lambda: self._paint_canvas_wall(widget, store=False))
        except Exception:
            pass

    def _paint_frames(self, refs=None):
        for child in self._iter_widgets(self):
            if isinstance(child, (ctk.CTkFrame, ctk.CTkTabview)) and child.winfo_ismapped():
                self._paint_canvas_wall(child, refs=refs)

    def _on_tab_changed(self):
        # 切页后重算可见控件区域，保证新页的渐变暗区与底图切片一致
        try:
            self.after(130, self.refresh_wallpaper)
        except Exception:
            pass

    def _paint_glass(self, widget, card_col, opacity, refs=None, only_missing=False):
        """给所有透明玻璃文字/日志贴对应位置的渐变底图切片。"""
        for child in widget.winfo_children():
            role = getattr(child, "_qt_role", None)
            if role in ("glass_text", "glass_log", "glass_logview", "glass_gauge", "glass_badge"):
                if only_missing and getattr(child, "_photo", None) is not None:
                    pass
                else:
                    cw, ch = child.winfo_width(), child.winfo_height()
                    if cw > 4 and ch > 4 and self.wall_scene is not None:
                        try:
                            photo = self._wall_crop(child, cw, ch, self.wall_scene, refs)
                            child.set_wall_photo(photo)
                        except Exception:
                            pass
            self._paint_glass(child, card_col, opacity, refs, only_missing)

    def _patch_missing_glass(self):
        try:
            T = self.T
            card_col = tuple(int(T["CARD"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
            self._paint_glass(self, card_col, self.card_opacity, only_missing=True)
        except Exception:
            pass

    def set_wallpaper(self, index):
        self.wall_index = int(index) % 4
        qt.save_theme(self.theme_name, self.wall_index, self.card_opacity)
        self.refresh_wallpaper()
        self.render_wallpaper_choices()
        if getattr(self, "gallery", None) is not None and self.gallery.winfo_exists():
            self.after(120, self.render_gallery)
        self.add_log(f"已切换壁纸：{self.theme_name} · 第 {self.wall_index + 1} 张")

    # ---------- Themes ----------
    def on_theme_change(self, name, wall_index=None):
        self.theme_name = name
        self.wall_index = (1 if qt.category_of(name) == "赛车运动 · F1" else 0) if wall_index is None else wall_index
        self.apply_theme(self.theme_name)
        self.add_log(f"已切换皮肤：{name}（{qt.category_of(name)}）")

    def open_theme_gallery(self):
        if getattr(self, "gallery", None) is not None and self.gallery.winfo_exists():
            self.gallery.lift()
            self.gallery.focus_force()
            return
        T = self.T
        g = ctk.CTkToplevel(self)
        self.gallery = g
        self.gallery_cat = qt.category_of(self.theme_name)
        g.title("皮肤库 · 分类选择")
        g.geometry("680x520")
        g.minsize(600, 440)
        g.configure(fg_color=T["BG"])
        g.grid_columnconfigure(1, weight=1)
        g.grid_rowconfigure(0, weight=1)

        sidebar = tag(ctk.CTkFrame(g, fg_color=T["CARD"], corner_radius=14,
                                   border_width=1, border_color=T["CARD_BORDER"]), "card")
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(14, 8), pady=14)
        sidebar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(sidebar, text="皮肤分类", font=("Microsoft YaHei UI", 13, "bold"),
                     text_color=T["TEXT"]).grid(
            row=0, column=0, sticky="w", padx=14, pady=(16, 10))
        self.cat_buttons = {}
        for i, cat in enumerate(qt.CATEGORIES.keys(), start=1):
            b = tag(ctk.CTkButton(
                sidebar, text=cat, height=36, anchor="w", corner_radius=8,
                fg_color=T["TRACK"], hover_color=T["HOVER"], text_color=T["TEXT"],
                font=("Microsoft YaHei UI", 11),
                command=lambda c=cat: self.select_category(c)
            ), "cat_btn")
            b.grid(row=i, column=0, sticky="ew", padx=10, pady=3)
            self.cat_buttons[cat] = b

        right = ctk.CTkFrame(g, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(4, 14), pady=14)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)
        self.gallery_title = ctk.CTkLabel(
            right, text="", font=("Microsoft YaHei UI", 13, "bold"),
            text_color=T["TEXT"], anchor="w")
        self.gallery_title.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.gallery_list = tag(ctk.CTkScrollableFrame(
            right, fg_color=T["CARD"], corner_radius=14), "card")
        self.gallery_list.grid(row=1, column=0, sticky="nsew")
        self.gallery_list.grid_columnconfigure(0, weight=1)
        self.render_gallery()

    def select_category(self, cat):
        self.gallery_cat = cat
        self.render_gallery()

    def render_gallery(self):
        if not hasattr(self, "gallery_list") or not self.gallery_list.winfo_exists():
            return
        T = self.T
        cat = self.gallery_cat if self.gallery_cat in qt.CATEGORIES else "经典深色"
        names = qt.CATEGORIES[cat]
        self.gallery_title.configure(text=f"{cat}  ·  {len(names)} 款皮肤")
        for btn_cat, b in self.cat_buttons.items():
            active = btn_cat == cat
            b.configure(fg_color=T["ACCENT"] if active else T["TRACK"],
                        text_color="#FFFFFF" if active else T["TEXT"])
        for w in self.gallery_list.winfo_children():
            w.destroy()
        for i, name in enumerate(names):
            th = qt.get_theme(name)
            active = name == self.theme_name
            card = tag(ctk.CTkFrame(
                self.gallery_list,
                fg_color=T["INNER"] if active else T["CARD"],
                corner_radius=12, border_width=2 if active else 1,
                border_color=T["ACCENT"] if active else T["CARD_BORDER"],
                cursor="hand2"
            ), "gallery_card")
            card.grid(row=i, column=0, sticky="ew", padx=8, pady=6)
            card.grid_columnconfigure(0, weight=1)
            info = ctk.CTkFrame(card, fg_color="transparent")
            info.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
            title = f"{name}   · 使用中" if active else name
            ctk.CTkLabel(info, text=title, font=("Microsoft YaHei UI", 12, "bold"),
                         text_color=T["ACCENT2"] if active else T["TEXT"],
                         anchor="w").pack(anchor="w")
            ctk.CTkLabel(info, text=th["desc"], font=("Microsoft YaHei UI", 10),
                         text_color=T["MUTED"], anchor="w").pack(anchor="w")
            thumbs = ctk.CTkFrame(card, fg_color="transparent")
            thumbs.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
            for vi, wp in enumerate(qt.wallpaper_list(name)):
                if not Path(wp).exists():
                    continue
                im = Image.open(wp).convert("RGB").resize((118, 66), Image.LANCZOS)
                photo = ImageTk.PhotoImage(im)
                self._wall_refs.append(photo)
                chosen = active and vi == self.wall_index
                lbl = tk.Label(thumbs, image=photo, bd=0, cursor="hand2",
                               highlightthickness=2 if chosen else 0,
                               highlightbackground=T["ACCENT"],
                               highlightcolor=T["ACCENT"])
                lbl.pack(side="left", padx=(0, 6))
                lbl.bind("<Button-1>",
                         lambda e, n=name, v=vi: self.on_theme_change(n, v))
            info.bind("<Button-1>", lambda e, n=name: self.on_theme_change(n))
            for c in info.winfo_children():
                c.bind("<Button-1>", lambda e, n=name: self.on_theme_change(n))
            thumbs.bind("<Button-1>", lambda e, n=name: self.on_theme_change(n))
            card.bind("<Button-1>", lambda e, n=name: self.on_theme_change(n))

    def apply_to(self, widget, T):
        for child in widget.winfo_children():
            role = getattr(child, "_qt_role", None)
            if role in ("card", "inner_border"):
                child._qt_frosted = True
            if isinstance(child, ctk.CTkFrame):
                try:
                    if "transparent" in str(child.cget("fg_color")):
                        child._qt_frosted = True
                except Exception:
                    pass
            cfg = {}
            if role == "card":
                # 卡片不画纯色底，让磨砂壁纸直接透出，避免换肤瞬间的白条
                cfg = {"fg_color": "transparent", "border_color": T["CARD_BORDER"]}
            elif role == "inner_border":
                cfg = {"fg_color": "transparent", "border_color": T["CARD_BORDER"]}
            elif role == "glass_text":
                child.configure(text_color=T[getattr(child, "_qt_color_key", "TEXT")],
                                bg=T["CARD"])
            elif role == "glass_badge":
                child.configure(text_color=T[self.status_color_key], bg=T["CARD"])
            elif role in ("glass_log", "glass_logview"):
                child.configure(text_color=T["TEXT"], bg=T["CARD"])
                if role == "glass_logview":
                    try:
                        child.set_scroll_colors(T["TRACK"], T["CARD"], T["HOVER"])
                    except Exception:
                        pass
            elif role == "primary_btn":
                cfg = {"fg_color": T["ACCENT"], "hover_color": T["ACCENT_HOVER"],
                       "text_color": "#FFFFFF"}
            elif role == "ghost_btn":
                cfg = {"fg_color": T["TRACK"], "hover_color": T["HOVER"],
                       "text_color": T["TEXT"]}
            elif role == "slider_pause":
                cfg = {"fg_color": T["TRACK"], "progress_color": T["ACCENT"],
                       "button_color": T["ACCENT2"], "button_hover_color": T["ACCENT"]}
            elif role == "slider_warn":
                cfg = {"fg_color": T["TRACK"], "progress_color": T["WARN"],
                       "button_color": T["WARN"], "button_hover_color": T["WARN"]}
            elif role == "cat_btn":
                cfg = {"fg_color": T["TRACK"], "hover_color": T["HOVER"],
                       "text_color": T["TEXT"]}
            elif role in ("entry", "textbox"):
                cfg = {"fg_color": T["INNER"], "border_color": T["CARD_BORDER"],
                       "text_color": T["TEXT"]}
            elif role == "combo":
                cfg = {"fg_color": T["INNER"], "border_color": T["CARD_BORDER"],
                       "text_color": T["TEXT"], "button_color": T["TRACK"],
                       "button_hover_color": T["HOVER"],
                       "dropdown_fg_color": T["INNER"],
                       "dropdown_text_color": T["TEXT"],
                       "dropdown_hover_color": T["HOVER"]}
            elif role == "gallery_card":
                cfg = {"fg_color": T["CARD"], "border_color": T["CARD_BORDER"]}
            elif role == "canvas":
                try:
                    child.configure(bg=T["CARD"])
                except Exception:
                    pass
            elif role == "tabview":
                cfg = {"fg_color": "transparent", "border_width": 0,
                       "segmented_button_fg_color": T["TAB_SEG"],
                       "segmented_button_selected_color": T["TAB_SEL"],
                       "segmented_button_unselected_color": T["TAB_UNSEL"],
                       "segmented_button_selected_hover_color": T["ACCENT_HOVER"],
                       "segmented_button_unselected_hover_color": T["HOVER"]}
                try:
                    child._segmented_button.configure(
                        border_width=0,
                        selected_text_color="#FFFFFF", unselected_text_color=T["MUTED"],
                        text_color=T["TEXT"])
                except Exception:
                    pass
            if cfg:
                try:
                    child.configure(**cfg)
                except Exception:
                    pass
            self.apply_to(child, T)

    def apply_theme(self, name):
        self.theme_name = name if name in qt.THEMES else "深海蓝"
        self.T = qt.get_theme(self.theme_name)
        T = self.T
        ctk.set_appearance_mode(T["appearance"])
        qt.save_theme(self.theme_name, self.wall_index, self.card_opacity)
        self.configure(fg_color=T["BG"])
        self.apply_to(self, T)
        # 带语义色的玻璃标签
        self.theme_name_lbl.configure(text_color=T["MUTED"])
        self.legend_warn.configure(text_color=T["WARN"])
        self.legend_stop.configure(text_color=T["DANGER"])
        self.warn_label.configure(text_color=T["WARN"])
        self.threshold_label.configure(text_color=T["ACCENT2"])
        self.opacity_label.configure(text_color=T["ACCENT2"])
        self.rate_big.configure(text_color=T["ACCENT2"])
        self.eta_big.configure(text_color=T["TEXT"])
        self.look_theme_name.configure(text=self.theme_name, text_color=T["TEXT"])
        self.look_theme_desc.configure(text=T["desc"], text_color=T["MUTED"])
        for f, key in getattr(self, "swatch_frames", []):
            f.configure(fg_color=T[key])
        self.set_status(
            {"OK": "监测中", "WARN": "已暂停", "MUTED": "已停止"}.get(
                self.status_color_key, "监测中"),
            self.status_color_key if self.status_color_key in ("OK", "WARN", "MUTED") else "OK")
        self.update_card(self.last_limits.get("five"), self.last_limits.get("five_reset"))
        self.draw_trend()
        self.draw_bars()
        self.update_tray()
        self.update_idletasks()
        self.refresh_wallpaper()
        self.render_wallpaper_choices()
        if getattr(self, "gallery", None) is not None and self.gallery.winfo_exists():
            self.after(120, self.render_gallery)

    # ---------- Tray ----------
    def setup_tray(self):
        if pystray is None:
            return
        menu = pystray.Menu(
            pystray.MenuItem("打开面板", lambda i, it: self.q.put(("show", None)), default=True),
            pystray.MenuItem("立即检查", lambda i, it: self.q.put(("check", None))),
            pystray.MenuItem("开始 / 停止监测", lambda i, it: self.q.put(("toggle", None))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda i, it: self.q.put(("quit", None))),
        )
        self.tray = pystray.Icon(
            "QuotaGuard", tray_image(None, self.T, self.threshold, self.warn_threshold),
            "额度守护", menu=menu
        )
        threading.Thread(target=self.tray.run, daemon=True).start()

    def update_tray(self):
        if self.tray is None:
            return
        five = self.last_limits.get("five")
        weekly = self.last_limits.get("weekly")
        try:
            self.tray.icon = tray_image(five, self.T, self.threshold, self.warn_threshold)
            self.tray.title = (f"额度守护 · 5h {five if five is not None else '--'}% / "
                               f"周 {weekly if weekly is not None else '--'}%")
        except Exception:
            pass

    # ---------- Data ----------
    def fetch_limits(self):
        try:
            if not SNAP_FILE.exists():
                return None
            doc = json.loads(SNAP_FILE.read_text(encoding="utf-8"))
            ts = datetime.strptime(doc.get("updated_at", ""), "%Y-%m-%d %H:%M:%S")
            if (datetime.now() - ts).total_seconds() > 40:
                self.q.put(("log", "读数快照已过期，等待读数进程更新"))
                return None
            if doc.get("error"):
                streak = doc.get("fail_streak", 1)
                if streak == 1 or streak % 6 == 0:
                    self.q.put(("log", f"读数短暂失败（第 {streak} 次，沿用上次额度）: {doc['error']}"))
                if doc.get("five") is None:
                    return None
            return {
                "five": doc.get("five"),
                "weekly": doc.get("weekly"),
                "five_reset": doc.get("five_reset"),
                "weekly_reset": doc.get("weekly_reset"),
            }
        except Exception as exc:
            self.q.put(("log", f"读取快照失败: {type(exc).__name__}: {exc}"))
            return None

    def start_worker(self):
        self.run_id += 1
        my_id = self.run_id
        self.worker = threading.Thread(target=self.poll_loop, args=(my_id,), daemon=True)
        self.worker.start()

    def poll_loop(self, my_id):
        while self.running.is_set() and my_id == self.run_id:
            data = self.fetch_limits()
            if data is not None and my_id == self.run_id:
                self.q.put(("limits", data))
                self.evaluate(data)
                vals = [v for v in (data.get("five"), data.get("weekly"))
                        if isinstance(v, (int, float))]
                try:
                    self.executor.tick(can_run=(min(vals) > self.threshold) if vals else True)
                except Exception as exc:
                    self.q.put(("log", f"托管调度异常: {type(exc).__name__}: {exc}"))
            for _ in range(self.interval):
                if not self.running.is_set() or my_id != self.run_id:
                    return
                time.sleep(1)

    def _set_warn_fired(self, flag):
        """预警只触发一次并落盘，避免重启界面/守护器后重复弹通知。"""
        if self.warn_fired == flag:
            return
        self.warn_fired = flag
        try:
            st = qg.load_state()
            st["warn_fired"] = flag
            qg.save_state(st)
        except Exception:
            pass

    def evaluate(self, data):
        vals = [v for v in (data.get("five"), data.get("weekly")) if isinstance(v, (int, float))]
        if not vals:
            return
        effective = min(vals)
        five = data.get("five")
        if five is not None and self.last_limits.get("five") is not None:
            if five - self.last_limits["five"] >= 8:
                self._set_warn_fired(False)
        if effective > self.warn_threshold + 5:
            self._set_warn_fired(False)

        if (self.threshold < effective <= self.warn_threshold
                and not self.warn_fired and self.guard_state != "PAUSED"):
            self._set_warn_fired(True)
            msg = f"额度剩 {effective}%（预警线 {self.warn_threshold}%），建议择机收尾"
            self.q.put(("log", msg))
            qs.add_event("WARN", msg)
            toast_notify("额度预警", msg)

        # 托管执行：完全由额度驱动，与桌面端 UIA 状态解耦，锁屏时同样有效
        if effective <= self.threshold:
            if self.executor.pause_all(f"额度 {effective}% ≤ {self.threshold}%"):
                self.q.put(("log", "托管任务已真暂停：执行进程终止，不再发出请求"))
                self.q.put(("tasks", self.executor.list_tasks()))
                toast_notify("额度守护 · 托管任务已暂停", "执行进程已终止，零额度损耗")
        elif self.executor.resume_all():
            self.q.put(("log", "额度已恢复，托管任务转入待续跑（从会话断点接着执行）"))
            self.q.put(("tasks", self.executor.list_tasks()))

        if effective <= self.threshold and self.guard_state != "PAUSED":
            self.guard_state = "PAUSED"
            st = qg.load_state()
            st.update({
                "status": "PAUSED", "five_hour_remaining": five,
                "weekly_remaining": data.get("weekly"),
                "paused_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "last_action": "PAUSE", "pause_count": st.get("pause_count", 0) + 1,
                "resume_prompt": qg.DEFAULT_RESUME_PROMPT,
            })
            qg.save_state(st)
            qg.write_checkpoint(st, [])
            msg = f"额度 {effective}% ≤ {self.threshold}%，已触发暂停并记录断点"
            self.q.put(("log", msg))
            qs.add_event("PAUSE", msg)
            toast_notify("额度守护 · 已暂停", msg)
            if self.uia_pause():
                self.q.put(("log", "已停止桌面端正在执行的任务"))
            else:
                self.q.put(("log", "桌面端窗口不可操作（可能已锁定或未显示），仅记录断点"))
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass
            self.q.put(("state", "PAUSED"))

        elif effective > self.threshold and self.guard_state == "PAUSED":
            if self.uia_resume():
                self.guard_state = "RUNNING"
                st = qg.load_state()
                st.update({
                    "status": "RUNNING", "resumed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "last_action": "RESUME", "resume_count": st.get("resume_count", 0) + 1,
                })
                qg.save_state(st)
                self.pending_resume = False
                msg = f"额度 {effective}% > {self.threshold}%，已自动投递续跑指令"
                self.q.put(("log", msg))
                qs.add_event("RESUME", msg)
                toast_notify("额度守护 · 已续跑", msg)
                self.q.put(("state", "RUNNING"))
            else:
                self.pending_resume = True
                self.q.put(("log", f"额度已恢复至 {effective}%，等待桌面端可见后自动续跑"))

        elif self.pending_resume and self.uia_resume():
            self.pending_resume = False
            self.guard_state = "RUNNING"
            st = qg.load_state()
            st["status"] = "RUNNING"
            qg.save_state(st)
            msg = "桌面端已恢复可见，已自动投递续跑指令"
            self.q.put(("log", msg))
            qs.add_event("RESUME", msg)
            toast_notify("额度守护 · 已续跑", msg)
            self.q.put(("state", "RUNNING"))

    # ---------- UIA actions ----------
    def uia_pause(self):
        try:
            w = qg.get_window()
            if w is None:
                return False
            wr = w.rectangle()
            controls = qg.find_controls(w)
            stop_btn = controls[1]
            if stop_btn is None or stop_btn.rectangle().left < wr.left:
                return False
            stop_btn.click_input()
            return True
        except Exception:
            return False

    def uia_resume(self):
        try:
            w = qg.get_window()
            if w is None:
                return False
            wr = w.rectangle()
            controls = qg.find_controls(w)
            edit = controls[2]
            if edit is None or edit.rectangle().left < wr.left:
                return False
            qg.send_message(w, edit, qg.DEFAULT_RESUME_PROMPT)
            return True
        except Exception:
            return False

    # ---------- Handlers ----------
    def on_slider(self, value):
        self.threshold = int(round(value))
        self.threshold_label.configure(
            text=f"≤ {self.threshold}% 暂停  /  > {self.threshold}% 继续")
        self.legend_stop.configure(text=f"暂停 {self.threshold}%")
        self.gauge_lines.configure(text=f"{self.warn_threshold}% / {self.threshold}%")
        self.draw_trend()
        self.update_tray()

    def on_warn_slider(self, value):
        self.warn_threshold = int(round(value))
        self.warn_label.configure(text=f"≤ {self.warn_threshold}% 提醒收尾")
        self.legend_warn.configure(text=f"预警 {self.warn_threshold}%")
        self.gauge_lines.configure(text=f"{self.warn_threshold}% / {self.threshold}%")
        self.draw_trend()
        self.update_tray()

    def on_opacity_slider(self, value):
        self.card_opacity = max(0.0, min(0.9, float(value) / 100.0))
        self.opacity_label.configure(text=f"{int(round(value))}%")
        qt.save_theme(self.theme_name, self.wall_index, self.card_opacity)
        if getattr(self, "_opacity_job", None):
            try:
                self.after_cancel(self._opacity_job)
            except Exception:
                pass
        self._opacity_job = self.after(90, self.refresh_wallpaper)

    def toggle_monitor(self):
        if self.running.is_set():
            self.running.clear()
            self.run_id += 1
            self.toggle_btn.configure(text="开始监测", fg_color=self.T["TRACK"],
                                      hover_color=self.T["HOVER"])
            self.set_status("已停止", "MUTED")
            self.add_log("监测已暂停（手动）")
            if self.executor.pause_all("手动停止监测"):
                self.add_log("托管任务同步真暂停，避免无人值守继续消耗额度")
                self._push_tasks()
        else:
            self.running.set()
            self.toggle_btn.configure(text="停止监测", fg_color=self.T["ACCENT"],
                                      hover_color=self.T["ACCENT_HOVER"])
            self.set_status("监测中", "OK")
            self.add_log("监测已启动")
            self.start_worker()

    def check_now(self):
        self.add_log("手动检查中...")
        data = self.fetch_limits()
        if data is None:
            self.add_log("检查失败：未能读取额度")
            return
        self.q.put(("limits", data))
        self.evaluate(data)
        vals = [v for v in (data.get("five"), data.get("weekly"))
                if isinstance(v, (int, float))]
        self.executor.tick(can_run=(min(vals) > self.threshold) if vals else True)
        self._push_tasks()

    def manual_resume(self):
        if self.uia_resume():
            self.pending_resume = False
            self.guard_state = "RUNNING"
            st = qg.load_state()
            st["status"] = "RUNNING"
            qg.save_state(st)
            self.q.put(("state", "RUNNING"))
            msg = "已向当前对话投递续跑指令"
            self.q.put(("log", msg))
            qs.add_event("RESUME", msg)
        else:
            self.add_log("无法投递：ChatGPT 窗口不可操作（可能已锁定或未显示）")

    def export_csv(self):
        from tkinter import filedialog
        default = f"codex_usage_{datetime.now().strftime('%Y-%m-%d')}.csv"
        path = filedialog.asksaveasfilename(
            title="导出用量历史", defaultextension=".csv",
            initialfile=default, filetypes=[("CSV 文件", "*.csv")]
        )
        if path:
            try:
                n = qs.export_csv(path)
                self.add_log(f"已导出 {n} 条历史记录至 {path}")
            except Exception as exc:
                self.add_log(f"导出失败: {exc}")

    def add_log(self, msg):
        self.q.put(("log", f"[{now_str()}] {msg}"))

    def clear_logs(self):
        self.log_lines = []
        self._last_log_body = ""
        self.log_box.clear()
        try:
            qg.LOG_FILE.write_text("", encoding="utf-8")
        except Exception:
            pass
        self.add_log("日志已清空")

    def export_logs(self):
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            title="导出运行日志", defaultextension=".log",
            initialfile=f"quota_guard_{datetime.now().strftime('%Y%m%d_%H%M')}.log",
            filetypes=[("日志文件", "*.log"), ("文本文件", "*.txt")])
        if not path:
            return
        try:
            Path(path).write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")
            self.add_log(f"已导出 {len(self.log_lines)} 条日志至 {path}")
        except Exception as exc:
            self.add_log(f"导出日志失败: {exc}")

    def set_status(self, text, color_key):
        self.status_color_key = color_key
        color = self.T[color_key]
        self.status_badge.configure(text=text, text_color=color)
        self._paint_glass(self.status_badge.master,
                          tuple(int(self.T["CARD"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)),
                          self.card_opacity)

    def update_card(self, pct, reset_hint):
        T = self.T
        weekly = self.last_limits.get("weekly")
        w_hint = self.last_limits.get("weekly_reset")
        color = (T["DANGER"] if pct is not None and pct <= self.threshold
                 else T["WARN"] if pct is not None and pct <= self.warn_threshold
                 else T["ACCENT"])
        w_color = (T["DANGER"] if weekly is not None and weekly <= self.threshold
                   else T["WARN"] if weekly is not None and weekly <= self.warn_threshold
                   else T["ACCENT"])
        # 原有两张卡片
        self.five_card["value"].configure(
            text="--%" if pct is None else f"{int(pct)}%", text_color=color)
        self.five_card["bar"].set(0 if pct is None else max(0.0, min(1.0, pct / 100.0)))
        self.five_card["bar"].configure(progress_color=color)
        self.five_card["hint"].configure(
            text=f"约 {reset_hint} 后重置" if reset_hint else "重置时间未知")
        self.week_card["value"].configure(
            text="--%" if weekly is None else f"{int(weekly)}%", text_color=w_color)
        self.week_card["bar"].set(0 if weekly is None else max(0.0, min(1.0, weekly / 100.0)))
        self.week_card["bar"].configure(progress_color=w_color)
        self.week_card["hint"].configure(
            text=f"约 {w_hint} 后重置" if w_hint else "重置时间未知")
        self.gauge_lines.configure(text=f"{self.warn_threshold}% / {self.threshold}%")

    # ---------- Charts ----------
    def draw_trend(self):
        T = self.T
        w = self.trend.winfo_width()
        h = self.trend.winfo_height()
        if w < 40 or h < 40:
            return
        self.trend.delete("all")
        self._canvas_wall_bg(self.trend)
        # 阈值虚线只画线，标签放在卡片标题行（避免与线重叠）
        for val, color in ((self.threshold, T["DANGER"]),
                           (self.warn_threshold, T["WARN"])):
            y = h - 10 - (val / 100.0) * (h - 22)
            self.trend.create_line(32, y, w - 10, y, fill=color, dash=(3, 5), width=1)
        for val in (0, 50, 100):
            y = h - 10 - (val / 100.0) * (h - 22)
            self.trend.create_text(24, y, text=f"{val}%", fill=T["MUTED"],
                                   anchor="e", font=("Consolas", 8))
        pts = qs.load_history(days=1)
        cutoff = time.time() - 3600
        recent = [p for p in pts if p["ts"] >= cutoff]
        if len(recent) < 2:
            self.trend.create_text(w / 2 + 10, h / 2, text="正在积累历史曲线...",
                                   fill=T["MUTED"], font=("Microsoft YaHei UI", 10))
            return
        t0, t1 = recent[0]["ts"], max(recent[-1]["ts"], recent[0]["ts"] + 60)
        coords = []
        for p in recent:
            x = 36 + ((p["ts"] - t0) / (t1 - t0)) * (w - 48)
            y = h - 10 - (p["five"] / 100.0) * (h - 22)
            coords.extend((x, y))
        self.trend.create_line(*coords, fill=T["ACCENT2"], width=2, smooth=True)
        x_last, y_last = coords[-2], coords[-1]
        self.trend.create_oval(x_last - 3, y_last - 3, x_last + 3, y_last + 3, fill=T["ACCENT2"])

    def draw_bars(self):
        T = self.T
        w = self.bar_canvas.winfo_width()
        h = self.bar_canvas.winfo_height()
        if w < 40 or h < 40:
            return
        self.bar_canvas.delete("all")
        self._canvas_wall_bg(self.bar_canvas)
        days = qs.daily_usage(qs.load_history(days=8), days=7)
        if not days:
            return
        slot = w / len(days)
        bar_w = min(48, slot * 0.52)
        base, top = h - 24, 16
        max_v = max(20, max(d["used"] for d in days))
        for i, d in enumerate(days):
            cx = (i + 0.5) * slot
            bh = (d["used"] / max_v) * (base - top) if d["used"] > 0 else 2
            color = T["ACCENT2"] if d["is_today"] else T["ACCENT"]
            self.bar_canvas.create_rectangle(cx - bar_w / 2, base - bh,
                                             cx + bar_w / 2, base, fill=color, outline="")
            self.bar_canvas.create_text(cx, base - bh - 8,
                                        text=f"{d['used']:.0f}%" if d["used"] >= 1 else "-",
                                        fill=T["TEXT"], font=("Consolas", 9))
            self.bar_canvas.create_text(cx, h - 10, text=d["date"][5:],
                                        fill=T["ACCENT2"] if d["is_today"] else T["MUTED"],
                                        font=("Consolas", 9))

    def refresh_stats(self):
        points = qs.load_history(days=8)
        daily = qs.daily_usage(points, days=7)
        today = daily[-1] if daily else {"used": 0}
        self.stat_today.configure(text=f"{today['used']:.0f}%")
        st = qg.load_state()
        self.stat_pauses.configure(text=f"{st.get('pause_count', 0)} 次")
        self.stat_resumes.configure(text=f"{st.get('resume_count', 0)} 次")
        self.draw_bars()
        events = qs.load_events(40)
        self.event_lines = [f"[{e['time'][5:]}] {e['kind']:6s} {e['detail']}" for e in events]
        self.event_box.set_lines(self.event_lines or ["暂无预警 / 暂停 / 续跑事件"])

    def drain_queue(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "limits":
                    self.last_limits = payload
                    self.update_card(payload.get("five"), payload.get("five_reset"))
                    self.update_tray()
                    self.draw_trend()
                    self.refresh_stats()
                    rate = qs.consumption_rate(qs.load_history(days=1))
                    five = payload.get("five")
                    if rate:
                        r, span, drop = rate
                        self.rate_big.configure(text=f"-{r:.2f}% / 分")
                        eta = ((five - self.threshold) / r) if isinstance(five, (int, float)) else None
                        self.eta_big.configure(text=qs.fmt_minutes(eta))
                    else:
                        self.rate_big.configure(text="等待数据")
                        self.eta_big.configure(text="计算中...")
                elif kind == "log":
                    body = payload[11:] if payload.startswith("[") and "]" in payload[:14] else payload
                    if body != self._last_log_body:
                        self._last_log_body = body
                        self.log_lines.append(payload)
                        if len(self.log_lines) > 500:
                            self.log_lines = self.log_lines[-500:]
                        self.log_box.set_lines(self.log_lines)
                    with qg.LOG_FILE.open("a", encoding="utf-8") as f:
                        f.write(payload + "\n")
                elif kind == "tasks":
                    self.refresh_task_list(payload)
                elif kind == "sessions":
                    self.apply_sessions(payload)
                elif kind == "task_event":
                    self.task_events.append(payload)
                    if len(self.task_events) > 200:
                        self.task_events = self.task_events[-200:]
                    self.task_log.set_lines(self.task_events)
                elif kind == "state":
                    self.set_status("已暂停" if payload == "PAUSED" else "监测中",
                                    "WARN" if payload == "PAUSED" else "OK")
                elif kind == "show":
                    self.deiconify()
                    self.lift()
                    self.focus_force()
                elif kind == "check":
                    self.check_now()
                elif kind == "toggle":
                    self.toggle_monitor()
                elif kind == "quit":
                    self.quit_app()
                    return
        except queue.Empty:
            pass
        self.after(120, self.drain_queue)

    def on_close(self):
        """关闭窗口默认隐藏到托盘，托盘菜单里的「退出」才真正结束。"""
        if self.tray is not None:
            self.withdraw()
            self.add_log("已隐藏到系统托盘（右键托盘图标可退出）")
        else:
            self.quit_app()

    def quit_app(self):
        if self.quitting:
            return
        self.quitting = True
        self.running.clear()
        self.run_id += 1
        try:
            self.executor.shutdown()
        except Exception:
            pass
        try:
            self.reader.terminate()
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()


def _acquire_single_instance():
    """防止重复双击启动多个守护器；已有实例时唤醒其窗口。"""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = wintypes.HANDLE
    mutex = k32.CreateMutexW(None, False, "Local\\QuotaGuardUI_SingleInstance")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        try:
            import win32con
            import win32gui

            def restore(hwnd, _):
                if win32gui.GetWindowText(hwnd) == "额度守护 · ChatGPT / Codex":
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    try:
                        win32gui.SetForegroundWindow(hwnd)
                    except Exception:
                        pass
            win32gui.EnumWindows(restore, None)
        except Exception:
            pass
        return None
    return mutex


if __name__ == "__main__":
    _instance_mutex = _acquire_single_instance()
    if _instance_mutex is not None:
        app = QuotaGuardApp()
        app.mainloop()
