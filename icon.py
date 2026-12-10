#!/usr/bin/env python3
"""生成加速器图标：闪电 + 速度线，橙色渐变。
纯标准库实现（不依赖 Pillow），任何环境都能跑。
用法: python3 icon.py <res目录>
"""
import math
import os
import struct
import sys
import zlib

BRAND = (255, 122, 24)
BRAND_DARK = (198, 58, 0)

BOLT = [
    (0.60, 0.02),
    (0.20, 0.58),
    (0.45, 0.58),
    (0.36, 0.98),
    (0.82, 0.40),
    (0.56, 0.40),
]

# 速度线（旋转矩形，用中心线段 + 半宽表示）
LINES = [((0.075, 0.335), (0.185, 0.225), 0.016),
         ((0.105, 0.455), (0.195, 0.355), 0.013)]

SS = 3  # 超采样


def scale_poly(w, h, s):
    return [((x - 0.5) * w * s + w / 2, (y - 0.5) * h * s + h / 2) for x, y in BOLT]


def line_quad(p1, p2, half_w, w, h):
    """把线段扩成四边形（归一化坐标），再缩放到像素。"""
    (x1, y1), (x2, y2) = p1, p2
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / L * half_w, dx / L * half_w
    pts = [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]
    return [(x * w, y * h) for x, y in pts]


def spans(poly, y):
    """扫描线求多边形在该行的内部区间。"""
    xs = []
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    xs.sort()
    return [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]


def lerp(a, b, t):
    return a + (b - a) * t


def render(kind, size):
    if kind == "banner":
        w, h = 320, 180
    else:
        w = h = size
    S = SS
    W, H = w * S, h * S

    if kind == "banner":
        poly_scale = 0.52
    elif kind == "legacy":
        poly_scale = 0.66
    elif kind == "round":
        poly_scale = 0.62
    else:
        poly_scale = 0.54
    bolt = scale_poly(W, H, poly_scale)
    line_polys = [line_quad(p1, p2, half, W, H) for p1, p2, half in LINES]

    radius = W * 0.30
    cx, cy, R = W / 2.0, H / 2.0, min(W, H) / 2.0

    out = bytearray(w * h * 4)

    for oy in range(h):
        # 累积缓冲：每个输出像素 4 个浮点
        acc = [0.0] * (w * 4)
        for sy in range(S):
            py = oy * S + sy + 0.5
            # 背景横向区间
            if kind == "legacy":
                if radius <= py <= H - radius:
                    xa, xb = 0.0, W
                else:
                    d = radius - py if py < radius else py - (H - radius)
                    if d >= radius:
                        xa = xb = 0.0
                    else:
                        dx = math.sqrt(max(0.0, radius * radius - d * d))
                        xa, xb = radius - dx, W - radius + dx
            elif kind == "round":
                d = abs(py - cy)
                if d >= R:
                    xa = xb = 0.0
                else:
                    half = math.sqrt(R * R - d * d)
                    xa, xb = cx - half, cx + half
            elif kind == "banner":
                xa, xb = 0.0, W
            else:  # foreground
                xa = xb = 0.0

            bolt_spans = spans(bolt, py)
            line_spans = [sp for lp in line_polys for sp in spans(lp, py)]

            for ox in range(w):
                for sx in range(S):
                    px = ox * S + sx + 0.5
                    r = g = b = a = 0.0
                    if xa <= px <= xb:
                        t = (px * 0.35 + py * 0.65) / max(1.0, W - 1.0)
                        r, g, b = (lerp(BRAND[0], BRAND_DARK[0], t),
                                   lerp(BRAND[1], BRAND_DARK[1], t),
                                   lerp(BRAND[2], BRAND_DARK[2], t))
                        a = 255.0
                        if kind == "legacy":
                            for s0, s1 in line_spans:
                                if s0 <= px <= s1:
                                    al = 110 / 255.0
                                    r, g, b = lerp(r, 255, al), lerp(g, 255, al), lerp(b, 255, al)
                                    break
                    if kind == "foreground":
                        if any(s0 <= px <= s1 for s0, s1 in bolt_spans):
                            r = g = b = 255.0
                            a = 255.0
                    else:
                        if a > 0 and any(s0 <= px <= s1 for s0, s1 in bolt_spans):
                            r = g = b = 255.0
                    i = ox * 4
                    acc[i] += r
                    acc[i + 1] += g
                    acc[i + 2] += b
                    acc[i + 3] += a

        n = S * S
        base = oy * w * 4
        for ox in range(w):
            i = ox * 4
            al = acc[i + 3] / n
            if al <= 0.5:
                continue  # 全透明
            # 反预乘：颜色按 alpha 加权平均
            wr = acc[i] / n
            wg = acc[i + 1] / n
            wb = acc[i + 2] / n
            k = al / 255.0
            out[base + i] = max(0, min(255, int(wr / k + 0.5)))
            out[base + i + 1] = max(0, min(255, int(wg / k + 0.5)))
            out[base + i + 2] = max(0, min(255, int(wb / k + 0.5)))
            out[base + i + 3] = max(0, min(255, int(al + 0.5)))
    return w, h, out


def png_bytes(w, h, rgba):
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw += rgba[y * w * 4:(y + 1) * w * 4]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def main():
    res = sys.argv[1] if len(sys.argv) > 1 else "res"
    for dpi, px in DENSITIES.items():
        d = os.path.join(res, "mipmap-" + dpi)
        os.makedirs(d, exist_ok=True)
        for kind, name, size in (
            ("legacy", "ic_launcher.png", px),
            ("round", "ic_launcher_round.png", px),
            ("foreground", "ic_launcher_foreground.png", int(px * 2.25)),
        ):
            w, h, buf = render(kind, size)
            open(os.path.join(d, name), "wb").write(png_bytes(w, h, buf))
    bdir = os.path.join(res, "mipmap-xhdpi")
    if os.path.isdir(bdir):
        w, h, buf = render("banner", 0)
        open(os.path.join(bdir, "ic_banner.png"), "wb").write(png_bytes(w, h, buf))
    print("图标已生成（纯标准库）")


if __name__ == "__main__":
    main()
