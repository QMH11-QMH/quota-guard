#!/usr/bin/env python3
"""为每套皮肤生成 4 张专属壁纸（程序化绘制 + F1 真车素材重绘涂装）。

-v0 主视觉 / -v1 主体视角 / -v2 第二视角 / -v3 极简暗纹
赛车运动 · F1 分类的 v1/v2 使用真实 F1 赛车照片并按车队配色重绘涂装。
"""

import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import quota_themes as qt

BASE = Path(__file__).resolve().parent
OUT = BASE / "wallpapers"
ASSETS = OUT / "assets"
W, H = 1280, 900


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def blend(a, b, t):
    return tuple(int(x * (1 - t) + y * t) for x, y in zip(a, b))


def gradient(bg, accent, accent2, dark, light, shift=0.0):
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    nx, ny = xx / W, yy / H
    cx = 0.16 + 0.18 * math.sin(shift * 2.1)
    cy = 0.12 + 0.16 * math.cos(shift * 1.7)
    base = np.array(hex_rgb(bg), dtype=np.float32)
    a1 = np.array(hex_rgb(accent), dtype=np.float32)
    a2 = np.array(hex_rgb(accent2), dtype=np.float32)
    d = np.array(hex_rgb(dark), dtype=np.float32)

    r1 = np.exp(-(((nx - cx) / 0.58) ** 2 + ((ny - cy) / 0.66) ** 2)) * 0.32
    r2 = np.exp(-(((nx - 0.86 + shift * 0.06) / 0.50) ** 2
                  + ((ny - 0.86) / 0.54) ** 2)) * 0.22
    vig = np.clip(((nx - 0.5) ** 2 + (ny - 0.5) ** 2) * 0.55, 0, 0.28)
    img = base[None, None, :] * (1 - r1[..., None] - r2[..., None]) \
        + a1[None, None, :] * r1[..., None] + a2[None, None, :] * r2[..., None]
    img = img * (1 - vig[..., None]) + d[None, None, :] * vig[..., None]
    noise = np.random.default_rng(42 + int(shift * 10)).normal(0, 1.4, (H, W, 1))
    return Image.fromarray(np.clip(img + noise, 0, 255).astype(np.uint8), "RGB")


def add_grid(draw, color, alpha=16, step=64):
    c = color + (alpha,)
    for x in range(0, W, step):
        draw.line((x, 0, x, H), fill=c, width=1)
    for y in range(0, H, step):
        draw.line((0, y, W, y), fill=c, width=1)


def compose(base, layer, blur=0):
    if blur:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")


def glow(base, accent, accent2, strength=1.0):
    gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(gl)
    d.ellipse((-220, -260, 620, 420), fill=hex_rgb(accent) + (int(48 * strength),))
    d.ellipse((780, 460, 1560, 1220), fill=hex_rgb(accent2) + (int(38 * strength),))
    return compose(base, gl, blur=95)


def f1_elements(d, accent, accent2, light, variant):
    """赛道弧线、方格旗、速度线。"""
    a, a2 = hex_rgb(accent), hex_rgb(accent2)
    if variant == 0:
        for r in range(4):
            for c in range(9):
                if (r + c) % 2 == 0:
                    x0, y0 = W - 260 + c * 26, 36 + r * 26
                    d.rectangle((x0, y0, x0 + 26, y0 + 26), fill=light + (24,))
        d.arc((-260, 180, 1180, 1420), start=196, end=330, fill=a + (120,), width=16)
        d.arc((-232, 208, 1208, 1392), start=196, end=330, fill=a2 + (85,), width=3)
        d.arc((420, -480, 1680, 780), start=100, end=215, fill=a2 + (65,), width=8)
    elif variant == 1:
        d.arc((-320, 320, 1420, 1680), start=190, end=305, fill=a + (105,), width=22)
        d.arc((-280, 360, 1460, 1640), start=190, end=305, fill=a2 + (75,), width=3)
        for r in range(3):
            for c in range(6):
                if (r + c) % 2 == 0:
                    x0, y0 = 40 + c * 24, 40 + r * 24
                    d.rectangle((x0, y0, x0 + 24, y0 + 24), fill=light + (18,))
    for i in range(22):
        y = 140 + i * 28 + (variant * 11) % 19
        x0 = 120 + (i * 53) % 420
        length = 180 + (i * 97) % 460
        d.line((x0, y, x0 + length, y), fill=a2 + (14 + (i % 5) * 6,), width=1 + (i % 3 == 0))
    d.polygon([(0, H), (0, H - 130), (W, H - 330), (W, H)], fill=a + (24,))


def decorate_category(d, cat, accent, accent2, light, dark, variant, idx):
    a, a2 = hex_rgb(accent), hex_rgb(accent2)
    if cat == "赛车运动 · F1":
        f1_elements(d, accent, accent2, light, variant)
    elif cat == "护眼自然":
        for k in range(4):
            pts = []
            for x in range(0, W + 20, 20):
                y = H * (0.46 + variant * 0.06 + k * 0.09) \
                    + math.sin(x / 170 + k * 1.3 + idx + variant) * (38 + k * 14)
                pts.append((x, y))
            pts += [(W, H), (0, H)]
            col = blend(hex_rgb(qt.get_theme(list(qt.THEMES)[idx])["CARD"]), a, 0.16 + k * 0.08)
            d.polygon(pts, fill=col + (30 + k * 10,))
    elif cat == "浅色明亮":
        for k in range(3):
            d.arc((-180 + k * 90 + variant * 40, 140 + k * 70,
                   980 + k * 140, 1260 + k * 60),
                  start=200, end=340, fill=a + (26,), width=2)
        d.ellipse((W - 340 - variant * 60, -180, W + 120 - variant * 60, 280),
                  fill=a2 + (20,))
    else:
        for k in range(5):
            r = 240 + k * 150 + variant * 35
            d.arc((W - r - 120, -r - 60, W + r - 120, r - 60),
                  start=60, end=240, fill=a2 + (18,), width=2)
        for k in range(30):
            x = (k * 197 + idx * 61 + variant * 29) % W
            y = (k * 131 + idx * 43 + variant * 71) % H
            d.ellipse((x, y, x + 2, y + 2), fill=light + (45,))


# ---------- F1 真车素材与车队涂装 ----------
def side_car(accent):
    """白底侧视 F1 赛车 -> 去白底 + 车队色涂装。"""
    src = Image.open(ASSETS / "f1_side.png").convert("RGB")
    arr = np.array(src, dtype=np.float32)
    mn = arr.min(axis=2)
    alpha = np.clip((246 - mn) * 7.0, 0, 255).astype(np.uint8)
    # 对深色车身染色，保留金/黑细节层次
    lum = arr.mean(axis=2)
    tint = np.array(hex_rgb(accent), dtype=np.float32)
    mask = np.clip((160 - lum) / 160.0, 0, 1)[..., None] * 0.58
    arr = arr * (1 - mask) + tint[None, None, :] * mask
    rgba = np.dstack((np.clip(arr, 0, 255).astype(np.uint8), alpha))
    return Image.fromarray(rgba, "RGBA")


def top_car(accent):
    """黑底俯拍 F1 赛车 -> 黄色涂装替换为车队色。"""
    src = Image.open(ASSETS / "f1_top.jpg").convert("RGB")
    arr = np.array(src, dtype=np.float32)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    yellow = (r > 105) & (g > 85) & (b < 105) & (r > b * 1.45)
    tint = np.array(hex_rgb(accent), dtype=np.float32)
    strength = np.clip((r + g) / 380.0, 0.35, 1.0)[..., None]
    tinted = tint[None, None, :] * strength
    arr[yellow] = (arr[yellow] * 0.18 + tinted[yellow] * 0.82)
    # 暗部融入背景
    arr = np.clip(arr * 0.90, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def paste_car(base, th, variant):
    a = th["ACCENT"]
    if variant == 1:
        car = side_car(a)
        cw = 960
        car = car.resize((cw, int(car.height * cw / car.width)), Image.LANCZOS)
        # 车底阴影
        sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        y = 620
        sd.ellipse((230, y - 24, 230 + cw, y + 42), fill=(0, 0, 0, 120))
        base = compose(base, sh, blur=26)
        base = base.convert("RGBA")
        base.alpha_composite(car, (175, 360))
        return base.convert("RGB")
    if variant == 2:
        car = top_car(a)
        cw = 1080
        car = car.resize((cw, int(car.height * cw / car.width)), Image.LANCZOS)
        base = base.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        # 羽化边缘融入背景
        mask = Image.new("L", car.size, 255)
        md = ImageDraw.Draw(mask)
        for i in range(60):
            val = int(255 * i / 60)
            md.rectangle((i, i, car.width - i, car.height - i), outline=val, width=1)
        car_rgba = car.convert("RGBA")
        car_rgba.putalpha(mask)
        overlay.alpha_composite(car_rgba, (100, 160))
        base = Image.alpha_composite(base, overlay)
        return base.convert("RGB")
    return base


def theme_wallpaper(th, idx, variant):
    cat = th["category"]
    is_light = th["appearance"] == "light"
    light = hex_rgb(th["TEXT"])
    dark = hex_rgb(th["BG"])

    img = gradient(th["BG"], th["CARD"], th["ACCENT"], th["BG"], th["TEXT"],
                   shift=variant * 0.8 + idx * 0.1)
    strength = 0.55 if variant == 3 else 1.0
    img = glow(img, th["ACCENT"], th["ACCENT2"], strength)

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    add_grid(d, light if not is_light else dark,
             alpha=10 if variant == 3 else 14,
             step=48 if variant == 3 else 64)
    decorate_category(d, cat, th["ACCENT"], th["ACCENT2"], light, dark,
                      variant, idx)
    img = compose(img, layer, blur=0)

    if cat == "赛车运动 · F1" and variant in (1, 2):
        img = paste_car(img, th, variant)
    return img


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    mapping = {}
    for i, (name, th) in enumerate(qt.THEMES.items()):
        files = []
        for v in range(4):
            slug = f"wp_{i:02d}_{v}.jpg"
            theme_wallpaper(th, i, v).save(OUT / slug, quality=86, optimize=True)
            files.append(slug)
        mapping[name] = files
    (OUT / "mapping.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print("generated", len(mapping) * 4, "wallpapers for", len(mapping), "themes")


if __name__ == "__main__":
    main()
