#!/usr/bin/env python3
"""内置皮肤库（按分类组织）：参考 Nord / Catppuccin / Tokyo Night / Dracula / Gruvbox、
浅色主题库与 F1 车队官方配色。
"""

import json
from pathlib import Path

STATE_DIR = Path(__file__).resolve().parent / ".workbuddy" / "quota_guard"
THEME_FILE = STATE_DIR / "theme.json"


def _t(name, desc, appearance, bg, card, border, inner, text, muted,
       accent, accent_hover, accent2, warn, danger, ok, track, hover,
       badge_bg, badge_border, tab_unsel, grid):
    return {
        "name": name, "desc": desc, "appearance": appearance,
        "BG": bg, "CARD": card, "CARD_BORDER": border, "INNER": inner,
        "TEXT": text, "MUTED": muted,
        "ACCENT": accent, "ACCENT_HOVER": accent_hover, "ACCENT2": accent2,
        "WARN": warn, "DANGER": danger, "OK": ok,
        "TRACK": track, "HOVER": hover,
        "BADGE_BG": badge_bg, "BADGE_BORDER": badge_border,
        "TAB_SEL": accent, "TAB_UNSEL": tab_unsel, "TAB_SEG": card,
        "GRID": grid,
    }


THEMES = {
    # ---------- 经典深色 ----------
    "深海蓝": _t(
        "深海蓝", "科技深邃 · 默认", "dark",
        "#0B1120", "#162033", "#24344F", "#0E1626", "#E8EEF9", "#8EA3C4",
        "#5B8CFF", "#4A7BEF", "#38BDF8", "#F59E0B", "#EF4444", "#22C55E",
        "#26354F", "#334870", "#12324A", "#1E4A6B", "#1B2740", "#4E6182"),
    "Nord 极地": _t(
        "Nord 极地", "北欧冰蓝 · 极简", "dark",
        "#2E3440", "#3B4252", "#4C566A", "#292E39", "#ECEFF4", "#A9B6C9",
        "#5E81AC", "#81A1C1", "#88C0D0", "#EBCB8B", "#BF616A", "#A3BE8C",
        "#434C5E", "#4C566A", "#3B4252", "#5E81AC", "#434C5E", "#4E5A6E"),
    "Catppuccin": _t(
        "Catppuccin", "柔和粉彩 · 护眼", "dark",
        "#1E1E2E", "#313244", "#45475A", "#181825", "#CDD6F4", "#A6ADC8",
        "#89B4FA", "#74C7EC", "#94E2D5", "#F9E2AF", "#F38BA8", "#A6E3A1",
        "#45475A", "#585B70", "#313244", "#585B70", "#45475A", "#585B70"),
    "Tokyo Night": _t(
        "Tokyo Night", "东京夜色 · 静谧", "dark",
        "#1A1B26", "#24283B", "#414868", "#16161E", "#C0CAF5", "#A9B1D6",
        "#7AA2F7", "#7DCFFF", "#BB9AF7", "#E0AF68", "#F7768E", "#9ECE6A",
        "#414868", "#565F89", "#24283B", "#414868", "#292E42", "#565F89"),
    "Dracula": _t(
        "Dracula", "暗夜紫红 · 鲜明", "dark",
        "#282A36", "#343746", "#6272A4", "#21222C", "#F8F8F2", "#A9B1C6",
        "#BD93F9", "#D6ACFF", "#8BE9FD", "#F1FA8C", "#FF5555", "#50FA7B",
        "#44475A", "#6272A4", "#343746", "#6272A4", "#44475A", "#6272A4"),
    "Gruvbox": _t(
        "Gruvbox", "复古暖棕 · 胶片感", "dark",
        "#282828", "#3C3836", "#504945", "#1D2021", "#EBDBB2", "#A89984",
        "#83A598", "#8EC07C", "#FABD2F", "#FE8019", "#FB4934", "#B8BB26",
        "#504945", "#665C54", "#3C3836", "#665C54", "#504945", "#665C54"),

    # ---------- 护眼自然 ----------
    "深林绿": _t(
        "深林绿", "低饱和 · 长时间护眼", "dark",
        "#141A17", "#223029", "#35473D", "#101613", "#E6EFE9", "#92A79C",
        "#5FD39A", "#8CE5BC", "#8DD8C0", "#E9C46A", "#E76F7A", "#A8D08D",
        "#35473D", "#466052", "#223029", "#466052", "#2B3A32", "#466052"),
    "暖炭琥珀": _t(
        "暖炭琥珀", "暖灰炭黑 · 阅读感", "dark",
        "#1C1C20", "#26262C", "#3A3A42", "#151519", "#F2F2F3", "#A8A8B0",
        "#F0A020", "#F7C56B", "#F5D08A", "#F0A020", "#E85D5D", "#8FD694",
        "#3A3A42", "#4A4A54", "#26262C", "#4A4A54", "#33333B", "#4A4A54"),

    # ---------- 浅色明亮 ----------
    "暖纸": _t(
        "暖纸", "纸质感 · 柔和浅色", "light",
        "#FAF8F4", "#FFFFFF", "#E8E2D8", "#F3EFE8", "#24211C", "#6B645A",
        "#B45F00", "#9A4F00", "#C2410C", "#D97706", "#DC2626", "#15803D",
        "#E8E2D8", "#DDD5C9", "#FFF9EE", "#E8D5B7", "#F0EAE0", "#C8BFB2"),
    "云白": _t(
        "云白", "清爽商务 · 明亮", "light",
        "#F5F7FA", "#FFFFFF", "#DCE3EE", "#EDF1F7", "#1C2430", "#5B6678",
        "#2563EB", "#1D4ED8", "#0891B2", "#D97706", "#DC2626", "#059669",
        "#DCE3EE", "#CBD5E5", "#E8F0FE", "#BFD4F7", "#E4EAF3", "#B7C3D6"),
    "玫瑰": _t(
        "玫瑰", "浅粉柔光 · 温润", "light",
        "#FBF5F6", "#FFFFFF", "#EFDDE2", "#F6ECEF", "#2A1C20", "#735B62",
        "#B83A5C", "#9E2F4C", "#A8557A", "#C27000", "#D12F4B", "#2E8B57",
        "#EFDDE2", "#E7CBD3", "#FCEBF0", "#EBC4D0", "#F3E3E8", "#D9BAC4"),

    # ---------- 赛车运动 / F1 车队 ----------
    "F1 法拉利红": _t(
        "F1 法拉利红", "Scuderia · 跃马赤红", "dark",
        "#160B0D", "#2A1216", "#5C1F28", "#12080A", "#F8ECEE", "#C49BA1",
        "#E8002D", "#FF3355", "#FFD12E", "#F59E0B", "#FF4D6D", "#4ADE80",
        "#4A1E25", "#6E2A34", "#3C141A", "#7A2E39", "#36151B", "#7A3A44"),
    "F1 迈凯伦橙": _t(
        "F1 迈凯伦橙", "McLaren · 木瓜橙", "dark",
        "#0E1418", "#1C262D", "#30414C", "#0A1014", "#EEF5F8", "#9FB4C0",
        "#FF8000", "#FFA03D", "#47C1FF", "#F59E0B", "#FF4D4D", "#4ADE80",
        "#30414C", "#435866", "#24323B", "#4E6675", "#26333C", "#4E6675"),
    "F1 银箭": _t(
        "F1 银箭", "Mercedes · 银箭青", "dark",
        "#0B1218", "#18242E", "#2E4350", "#080E13", "#EAF2F8", "#99B0C2",
        "#00D2BE", "#27E8D5", "#C8D6E0", "#F0B429", "#FF5C7A", "#5CE1A6",
        "#2E4350", "#415D6D", "#1E2E3A", "#3E5B6B", "#233442", "#415D6D"),
    "F1 红牛蓝": _t(
        "F1 红牛蓝", "Red Bull · 午夜竞速蓝", "dark",
        "#080D1F", "#121B3A", "#243463", "#060A18", "#E6EDFF", "#93A6D4",
        "#3671C6", "#5B95E8", "#60A5FA", "#FFD166", "#F7768E", "#9ECE6A",
        "#243463", "#30467E", "#18244D", "#364F8C", "#1B274F", "#364F8C"),
    "F1 阿尔派": _t(
        "F1 阿尔派", "Alpine · 蓝粉竞速", "dark",
        "#0E1326", "#1B2340", "#2E3A63", "#0A0E1D", "#EDF1FF", "#9AA8D0",
        "#0090FF", "#38B0FF", "#FF87BC", "#F9C74F", "#FF5C8A", "#5CE1A6",
        "#2E3A63", "#3E4D80", "#232D50", "#4A5C96", "#253052", "#3E4D80"),
    "赛道黑金": _t(
        "赛道黑金", "F1 奖杯 · 黑金旗舰", "dark",
        "#0A0A0C", "#18181C", "#33333A", "#060608", "#F2EFE9", "#A39E93",
        "#E5B93C", "#F5D77A", "#F5D77A", "#E5B93C", "#E10600", "#5CC98A",
        "#33333A", "#4A4A52", "#25252B", "#5A4C28", "#26262C", "#4A4A52"),
}

CATEGORIES = {
    "经典深色": ["深海蓝", "Nord 极地", "Catppuccin", "Tokyo Night", "Dracula", "Gruvbox"],
    "护眼自然": ["深林绿", "暖炭琥珀"],
    "浅色明亮": ["暖纸", "云白", "玫瑰"],
    "赛车运动 · F1": ["F1 法拉利红", "F1 迈凯伦橙", "F1 银箭", "F1 红牛蓝", "F1 阿尔派", "赛道黑金"],
}

for _cat, _names in CATEGORIES.items():
    for _n in _names:
        THEMES[_n]["category"] = _cat


WALL_DIR = Path(__file__).resolve().parent / "wallpapers"
try:
    _MAP = json.loads((WALL_DIR / "mapping.json").read_text(encoding="utf-8"))
except Exception:
    _MAP = {}
for _n, _slugs in _MAP.items():
    if _n in THEMES:
        THEMES[_n]["wallpapers"] = [str(WALL_DIR / s) for s in _slugs]


def wallpaper_list(name):
    return THEMES.get(name, {}).get("wallpapers", [])


def wallpaper_path(name, index=0):
    lst = wallpaper_list(name)
    if not lst:
        return None
    return lst[index % len(lst)]


def get_theme(name):
    return THEMES.get(name) or THEMES["深海蓝"]


def load_theme():
    """返回 (皮肤名, 壁纸索引, 面板不透明度 0-1)。"""
    try:
        if THEME_FILE.exists():
            doc = json.loads(THEME_FILE.read_text(encoding="utf-8"))
            name = doc.get("theme")
            if name in THEMES:
                return (name, int(doc.get("wallpaper_index", 0)) % 4,
                        float(doc.get("opacity", 0.48)))
    except Exception:
        pass
    return "深海蓝", 0, 0.48


def save_theme(name, wallpaper_index=0, opacity=0.48):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    THEME_FILE.write_text(
        json.dumps({"theme": name, "wallpaper_index": wallpaper_index,
                    "opacity": round(float(opacity), 2)}, ensure_ascii=False),
        encoding="utf-8")


def category_of(name):
    return THEMES.get(name, {}).get("category", "经典深色")


def load_theme_name():
    try:
        if THEME_FILE.exists():
            name = json.loads(THEME_FILE.read_text(encoding="utf-8")).get("theme")
            if name in THEMES:
                return name
    except Exception:
        pass
    return "深海蓝"


def save_theme_name(name):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    THEME_FILE.write_text(json.dumps({"theme": name}, ensure_ascii=False), encoding="utf-8")
