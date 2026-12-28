#!/usr/bin/env python3
"""透明玻璃控件：文字与仪表盘直接浮在磨砂壁纸上，无纯色底块。"""

import math
import tkinter as tk
from tkinter import font as tkfont


def parse_font(font):
    if isinstance(font, tkfont.Font):
        return font
    if isinstance(font, (tuple, list)):
        family = font[0] if len(font) > 0 else "Microsoft YaHei UI"
        size = font[1] if len(font) > 1 else 11
        weight = font[2] if len(font) > 2 else "normal"
        return tkfont.Font(family=family, size=size, weight=weight)
    return tkfont.Font(family="Microsoft YaHei UI", size=11)


def wrap_text(text, fnt, max_width):
    if not max_width or max_width <= 0:
        return [text]
    lines = []
    for raw in str(text).split("\n"):
        if fnt.measure(raw) <= max_width:
            lines.append(raw)
            continue
        cur = ""
        for ch in raw:
            if cur and fnt.measure(cur + ch) > max_width:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    return lines or [""]


class GlassLabel(tk.Canvas):
    """背景完全透明的文字标签。"""

    def __init__(self, master, text="", font=("Microsoft YaHei UI", 11),
                 text_color="#FFFFFF", anchor="w", wraplength=0,
                 padx=0, pady=0, **kw):
        super().__init__(master, highlightthickness=0, bd=0, takefocus=0, **kw)
        self._text = str(text)
        self._font = parse_font(font)
        self._font_spec = font
        self._color = text_color
        self._anchor = anchor
        self._wraplength = wraplength
        self._padx = padx
        self._pady = pady
        self._photo = None
        self._qt_role = "glass_text"
        self._relayout()

    def _lines(self):
        return wrap_text(self._text, self._font, self._wraplength)

    def _relayout(self):
        lines = self._lines()
        w = max(self._font.measure(s) for s in lines) + 2 * self._padx + 4
        line_h = self._font.metrics("linespace")
        h = line_h * len(lines) + 2 * self._pady + 2
        self.configure(width=max(2, int(w)), height=max(2, int(h)))
        self._redraw()

    def set_wall_photo(self, photo):
        self._photo = photo
        self._redraw()

    def _redraw(self):
        self.delete("all")
        if self._photo is not None:
            self.create_image(0, 0, anchor="nw", image=self._photo)
        lines = self._lines()
        line_h = self._font.metrics("linespace")
        w = int(self.cget("width"))
        a = self._anchor
        x = (w - self._padx - 2 if a == "e" else
             w / 2 if a == "center" else self._padx + 2)
        y0 = self._pady + 1
        for i, s in enumerate(lines):
            anchor_v = "nw" if a == "w" else ("ne" if a == "e" else "n")
            self.create_text(x, y0 + i * line_h, text=s, fill=self._color,
                             font=self._font, anchor=anchor_v)

    def configure(self, **kw):
        need_layout = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            need_layout = True
        if "font" in kw:
            self._font_spec = kw.pop("font")
            self._font = parse_font(self._font_spec)
            need_layout = True
        if "text_color" in kw:
            self._color = kw.pop("text_color")
        if "wraplength" in kw:
            self._wraplength = kw.pop("wraplength")
            need_layout = True
        if "anchor" in kw:
            self._anchor = kw.pop("anchor")
        if kw:
            super().configure(**kw)
        if need_layout:
            self._relayout()
        else:
            self._redraw()
        return self

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "text_color":
            return self._color
        return super().cget(key)


class GlassLog(tk.Canvas):
    """透明日志/事件面板。"""

    def __init__(self, master, font=("Consolas", 10), text_color="#FFFFFF",
                 line_height=16, **kw):
        super().__init__(master, highlightthickness=0, bd=0, takefocus=0, **kw)
        self._font = parse_font(font)
        self._color = text_color
        self._line_h = line_height
        self._lines = []
        self._photo = None
        self._qt_role = "glass_log"
        self.bind("<Configure>", lambda e: self._redraw())

    def set_wall_photo(self, photo):
        self._photo = photo
        self._redraw()

    def set_lines(self, lines):
        self._lines = [str(x) for x in lines]
        self._redraw()

    def _redraw(self):
        self.delete("all")
        if self._photo is not None:
            self.create_image(0, 0, anchor="nw", image=self._photo)
        h = self.winfo_height()
        max_lines = max(1, int((h - 8) // self._line_h))
        for i, s in enumerate(self._lines[-max_lines:]):
            self.create_text(10, 4 + i * self._line_h, text=s, fill=self._color,
                             font=self._font, anchor="nw")

    def configure(self, **kw):
        if "text_color" in kw:
            self._color = kw.pop("text_color")
        if kw:
            super().configure(**kw)
        self._redraw()
        return self


class ScrollGlassLog(tk.Frame):
    """可滚动、自动跟底、可清空的透明日志视图（背景透出磨砂壁纸）。"""

    def __init__(self, master, font=("Consolas", 10), text_color="#FFFFFF",
                 line_height=18, **kw):
        bg = kw.pop("bg", None) or "#1B2340"
        h = kw.pop("height", None)
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, **kw)
        self._font = parse_font(font)
        self._color = text_color
        self._line_h = max(line_height, self._font.metrics("linespace") + 3)
        self._lines = []
        self._photo = None
        self._follow = True
        self._qt_role = "glass_logview"
        self.canvas = tk.Canvas(self, height=h or 160, highlightthickness=0, bd=0,
                                takefocus=0, bg=self.cget("bg"))
        # 自绘细滚动条：Windows 原生 tk.Scrollbar 会强绘白色滑块，破坏玻璃质感
        self.scroll = tk.Canvas(self, width=8, highlightthickness=0, bd=0,
                                takefocus=0, bg="#1B2340")
        self._thumb = self.scroll.create_rectangle(1, 0, 7, 0, fill="#2E3A63",
                                                   outline="")
        self._scroll_top, self._scroll_bottom = 0.0, 1.0
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scroll.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Configure>", lambda e: self._redraw())
        self.scroll.bind("<Configure>", lambda e: self._draw_thumb(
            self._scroll_top, self._scroll_bottom))
        self.scroll.bind("<ButtonPress-1>", self._scroll_jump)
        self.scroll.bind("<B1-Motion>", self._scroll_jump)

    def set_scroll_colors(self, track, trough, hover):
        self.scroll.configure(bg=trough)
        self.scroll.itemconfigure(self._thumb, fill=track)
        self._draw_thumb(self._scroll_top, self._scroll_bottom)

    def _draw_thumb(self, top, bottom):
        h = max(1, self.scroll.winfo_height())
        y0 = int(float(top) * h)
        y1 = max(y0 + 14, int(float(bottom) * h))
        self.scroll.coords(self._thumb, 1, y0, 7, min(h - 1, y1))
        self.scroll.tag_raise(self._thumb)

    def _scroll_jump(self, event):
        frac = event.y / max(1, self.scroll.winfo_height())
        span = max(0.0, self._scroll_bottom - self._scroll_top)
        self.canvas.yview_moveto(max(0.0, min(1.0, frac - span / 2)))

    def _on_wheel(self, event):
        top, bottom = self.canvas.yview()
        self._follow = bottom >= 0.995

    def _on_scroll(self, top, bottom):
        top, bottom = float(top), float(bottom)
        self._scroll_top, self._scroll_bottom = top, bottom
        self._draw_thumb(top, bottom)
        self._follow = bottom >= 0.995
        if self._photo is not None and self._photo_item is not None:
            total = max(1, len(self._lines) * self._line_h + 8)
            self.canvas.coords(self._photo_item, 0, top * total)

    def set_wall_photo(self, photo):
        self._photo = photo
        self._redraw()

    def set_lines(self, lines):
        self._lines = [str(x) for x in lines][-500:]
        self._follow = True
        self._redraw()

    def append(self, line):
        self._lines.append(str(line))
        self._lines = self._lines[-500:]
        self._redraw()

    def clear(self):
        self._lines = []
        self._follow = True
        self._redraw()

    def configure(self, **kw):
        if "text_color" in kw:
            self._color = kw.pop("text_color")
        bg = kw.pop("bg", None)
        if kw:
            super().configure(**kw)
        if bg:
            self.canvas.configure(bg=bg)
        self._redraw()
        return self

    def _redraw(self):
        c = self.canvas
        c.delete("all")
        w = max(1, c.winfo_width())
        h = max(1, c.winfo_height())
        total = max(h, len(self._lines) * self._line_h + 8)
        self._photo_item = None
        if self._photo is not None:
            top, _ = c.yview()
            self._photo_item = c.create_image(0, float(top) * total,
                                              anchor="nw", image=self._photo)
        for i, s in enumerate(self._lines):
            c.create_text(10, 4 + i * self._line_h, text=s, fill=self._color,
                          font=self._font, anchor="nw")
        c.configure(scrollregion=(0, 0, w, total))
        if self._follow:
            c.yview_moveto(1.0)
            if self._photo is not None:
                top, _ = c.yview()
                c.coords(self._photo_item, 0, float(top) * total)


def _cap_arc(canvas, box, start, extent, color, width):
    """画圆环弧并在两端补圆点，得到圆润端点。"""
    if extent <= 0.4:
        return
    canvas.create_arc(box, start=start, extent=extent, style="arc",
                      outline=color, width=width)
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2
    rx = (box[2] - box[0]) / 2
    ry = (box[3] - box[1]) / 2
    for a in (start, start + extent):
        rad = math.radians(a)
        px, py = cx + rx * math.cos(rad), cy + ry * math.sin(rad)
        r = width / 2
        canvas.create_oval(px - r, py - r, px + r, py + r, fill=color, outline="")


class GaugeDial(tk.Canvas):
    """现代圆环额度仪表：270° 圆润进度环 + 内圈刻度 + 中央数字，无指针。"""

    def __init__(self, master, width=300, height=200, title="5 小时额度",
                 threshold=10, warn=25, **kw):
        super().__init__(master, width=width, height=height,
                         highlightthickness=0, bd=0, takefocus=0, **kw)
        self._title = title
        self._threshold = threshold
        self._warn = warn
        self._pct = None
        self._hint = ""
        self._sub = ""
        self._T = {}
        self._photo = None
        self._qt_role = "glass_gauge"
        self.bind("<Configure>", lambda e: self._redraw())

    def set_wall_photo(self, photo):
        self._photo = photo
        self._redraw()

    def update_gauge(self, pct, T, hint="", sub="", threshold=None, warn=None):
        self._pct = pct
        self._T = T
        self._hint = hint
        self._sub = sub
        if threshold is not None:
            self._threshold = threshold
        if warn is not None:
            self._warn = warn
        self._redraw()

    def _redraw(self):
        T = self._T
        if not T:
            return
        self.delete("all")
        if self._photo is not None:
            self.create_image(0, 0, anchor="nw", image=self._photo)
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 60:
            return
        cx, cy = w / 2, h / 2 + 6
        r = min(w * 0.32, h * 0.43)
        box = (cx - r, cy - r, cx + r, cy + r)
        start, extent = 135, 270
        ring_w = 14

        # 柔和底环
        _cap_arc(self, box, start, extent, T["TRACK"], ring_w)
        # 内圈细装饰环
        inner_r = r - 16
        self.create_arc((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r),
                        start=start, extent=extent, style="arc",
                        outline=T["GRID"], width=1)

        # 刻度：贴在内装饰环内侧，短而淡，避免越出画布形成零散杂线
        for val in range(0, 101, 10):
            ang = math.radians(start + extent * val / 100.0)
            long = val in (0, 50, 100)
            r1, r2 = inner_r - (9 if long else 6), inner_r - 3
            self.create_line(cx + r1 * math.cos(ang), cy + r1 * math.sin(ang),
                             cx + r2 * math.cos(ang), cy + r2 * math.sin(ang),
                             fill=T["MUTED"] if long else T["GRID"], width=1)

        pct = self._pct
        color = (T["DANGER"] if pct is not None and pct <= self._threshold
                 else T["WARN"] if pct is not None and pct <= self._warn
                 else T["ACCENT2"])

        # 阈值位置小标记点
        for val, col in ((self._threshold, T["DANGER"]), (self._warn, T["WARN"])):
            ang = math.radians(start + extent * val / 100.0)
            mx, my = cx + r * math.cos(ang), cy + r * math.sin(ang)
            self.create_oval(mx - 3, my - 3, mx + 3, my + 3, fill=col, outline=T["CARD"])

        # 当前进度环（叠加在底环之上）
        if pct is not None:
            frac = max(0.0, min(1.0, float(pct) / 100.0))
            _cap_arc(self, box, start, extent * frac, color, ring_w)

        f_title = tkfont.Font(family="Microsoft YaHei UI", size=9, weight="bold")
        f_num = tkfont.Font(family="Segoe UI", size=28, weight="bold")
        f_hint = tkfont.Font(family="Microsoft YaHei UI", size=9)
        self.create_text(cx, cy - 34, text=self._title, fill=T["MUTED"],
                         font=f_title, anchor="center")
        self.create_text(cx, cy - 8, text="--%" if pct is None else f"{int(pct)}%",
                         fill=color, font=f_num, anchor="center")
        self.create_text(cx, cy + 28, text=self._hint, fill=T["MUTED"],
                         font=f_hint, anchor="center")
        if self._sub:
            self.create_text(cx, cy + 44, text=self._sub, fill=T["ACCENT2"],
                             font=f_hint, anchor="center")

    @staticmethod
    def _font_px(fnt, text):
        return fnt.measure(text)


class GaugeRing(tk.Canvas):
    """圆环进度（每周额度），与仪表盘同风格。"""

    def __init__(self, master, size=132, **kw):
        super().__init__(master, width=size, height=size,
                         highlightthickness=0, bd=0, takefocus=0, **kw)
        self._pct = None
        self._T = {}
        self._hint = ""
        self._photo = None
        self._qt_role = "glass_gauge"
        self.bind("<Configure>", lambda e: self._redraw())

    def set_wall_photo(self, photo):
        self._photo = photo
        self._redraw()

    def update_gauge(self, pct, T, hint="", threshold=10, warn=25):
        self._pct, self._T = pct, T
        self._threshold, self._warn = threshold, warn
        self._redraw()

    def _redraw(self):
        T = self._T
        if not T:
            return
        self.delete("all")
        if self._photo is not None:
            self.create_image(0, 0, anchor="nw", image=self._photo)
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 40:
            return
        pad = 12
        box = (pad, pad, w - pad, h - pad)
        _cap_arc(self, box, -90, 360, T["TRACK"], 10)
        pct = self._pct
        color = (T["DANGER"] if pct is not None and pct <= self._threshold
                 else T["WARN"] if pct is not None and pct <= self._warn
                 else T["ACCENT2"])
        if pct is not None:
            frac = max(0.004, min(1.0, float(pct) / 100.0))
            _cap_arc(self, box, -90, 360 * frac, color, 10)
        f1 = tkfont.Font(family="Segoe UI", size=22, weight="bold")
        f2 = tkfont.Font(family="Microsoft YaHei UI", size=9)
        self.create_text(w / 2, h / 2 - 10, text="--%" if pct is None else f"{int(pct)}%",
                         fill=color, font=f1, anchor="center")
        self.create_text(w / 2, h / 2 + 14, text="每周额度", fill=T["MUTED"],
                         font=f2, anchor="center")
