#!/usr/bin/env python3
"""生成加速器图标：闪电 + 速度线，橙色品牌渐变。
用法: python3 icon.py <res目录>
"""
import os
import sys

from PIL import Image, ImageDraw

BRAND = (255, 122, 24)
BRAND_DARK = (198, 58, 0)
WHITE = (255, 255, 255, 255)

BOLT = [
    (0.60, 0.02),
    (0.20, 0.58),
    (0.45, 0.58),
    (0.36, 0.98),
    (0.82, 0.40),
    (0.56, 0.40),
]

SS = 4  # supersample


def gradient(size, c1, c2):
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x * 0.35 + y * 0.65) / (size - 1)
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                255,
            )
    return img


def bolt_points(box, scale=1.0):
    w, h = box
    pts = []
    for x, y in BOLT:
        pts.append(((x - 0.5) * w * scale + w / 2, (y - 0.5) * h * scale + h / 2))
    return pts


def speed_lines(draw, size, color):
    """左上角两道斜线，暗示速度。"""
    w = size * 0.030
    for i, (x0, y0, x1, y1) in enumerate(
        [(0.07, 0.34, 0.19, 0.22), (0.10, 0.46, 0.20, 0.36)]
    ):
        draw.line(
            [(x0 * size, y0 * size), (x1 * size, y1 * size)],
            fill=color,
            width=max(1, int(w * (1 - i * 0.25))),
        )


def legacy(size):
    s = size * SS
    img = gradient(s, BRAND, BRAND_DARK)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, s - 1, s - 1], radius=int(s * 0.30), fill=255
    )
    img.putalpha(mask)
    d = ImageDraw.Draw(img)
    speed_lines(d, s, (255, 255, 255, 110))
    d.polygon(bolt_points((s * 0.66, s * 0.66), 1.0), fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def round_icon(size):
    s = size * SS
    img = gradient(s, BRAND, BRAND_DARK)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, s - 1, s - 1], fill=255)
    img.putalpha(mask)
    d = ImageDraw.Draw(img)
    d.polygon(bolt_points((s * 0.60, s * 0.60), 1.0), fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def foreground(size):
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 安全区 66/108 ≈ 0.61，留一点内缩
    d.polygon(bolt_points((s * 0.54, s * 0.54), 1.0), fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def banner(size_w, size_h):
    s = max(size_w, size_h) * SS
    img = gradient(s, BRAND, BRAND_DARK).resize((size_w * SS, size_h * SS))
    d = ImageDraw.Draw(img)
    box = (size_h * SS * 0.7, size_h * SS * 0.7)
    d.polygon(
        bolt_points(box, 1.0),
        fill=WHITE,
    )
    return img.resize((size_w, size_h), Image.LANCZOS)


DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def main():
    res = sys.argv[1] if len(sys.argv) > 1 else "res"
    for dpi, px in DENSITIES.items():
        d = os.path.join(res, f"mipmap-{dpi}")
        os.makedirs(d, exist_ok=True)
        legacy(px).save(os.path.join(d, "ic_launcher.png"))
        round_icon(px).save(os.path.join(d, "ic_launcher_round.png"))
        foreground(int(px * 2.25)).save(os.path.join(d, "ic_launcher_foreground.png"))
    # TV banner（有的有有的没有，缺了也无所谓）
    b = os.path.join(res, "mipmap-xhdpi")
    if os.path.isdir(b):
        banner(320, 180).save(os.path.join(b, "ic_banner.png"))
    print("图标已生成")


if __name__ == "__main__":
    main()
