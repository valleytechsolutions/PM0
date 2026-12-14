#!/usr/bin/env python3
"""Render the original PM0 crown badge to 4096- and 512-pixel PNGs.

The geometry matches ``packaging/icon.svg`` and uses Pillow only. It has no
font or network dependency, so generated assets are reproducible on Linux.
"""

from pathlib import Path
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
INK = "#061b15"
RING = "#278c66"
STEM = "#20b985"
BAND = "#2fe39a"
GEM = "#d8ffe9"
TYPE = "#e8fff2"


def quadratic(start, control, end, steps=48):
    for i in range(steps + 1):
        t = i / steps
        yield ((1 - t) ** 2 * start[0] + 2 * (1 - t) * t * control[0] + t**2 * end[0],
               (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * control[1] + t**2 * end[1])


def draw_icon(size=4096):
    scale = size / 512
    canvas = Image.new("RGB", (size, size), "#ffffff")
    draw = ImageDraw.Draw(canvas)

    def pt(x, y):
        return round(x * scale), round(y * scale)

    def rect(x0, y0, x1, y1):
        return (*pt(x0, y0), *pt(x1, y1))

    def line(points, fill, width):
        scaled = [pt(*p) for p in points]
        w = round(width * scale)
        draw.line(scaled, fill=fill, width=w, joint="curve")
        radius = w / 2
        for x, y in (scaled[0], scaled[-1]):
            draw.ellipse((round(x - radius), round(y - radius),
                          round(x + radius), round(y + radius)), fill=fill)

    draw.rounded_rectangle(rect(16, 16, 496, 496), radius=round(94 * scale), fill=INK)
    draw.ellipse(rect(52, 52, 460, 460), outline=RING, width=round(10 * scale))
    for polygon in (
        ((137, 187), (161, 187), (186, 277), (163, 277)),
        ((243, 137), (269, 137), (269, 277), (243, 277)),
        ((351, 187), (375, 187), (349, 277), (326, 277)),
    ):
        draw.polygon([pt(*p) for p in polygon], fill=STEM)
    band = list(quadratic((129, 247), (256, 314), (383, 247)))
    band += [(360, 314)]
    band += list(quadratic((360, 314), (256, 350), (152, 314)))
    draw.polygon([pt(*p) for p in band], fill=BAND)
    for cx, cy, r in ((149, 175, 20), (256, 125, 22), (363, 175, 20)):
        draw.ellipse(rect(cx - r, cy - r, cx + r, cy + r), fill=GEM)

    line([(151, 405), (151, 351), (179, 351)], TYPE, 16)
    p_curve = list(quadratic((179, 351), (203, 351), (203, 374)))
    p_curve += list(quadratic((203, 374), (203, 397), (179, 397)))
    p_curve += [(151, 397)]
    line(p_curve, TYPE, 16)
    line([(221, 405), (221, 351), (249, 381), (277, 351), (277, 405)], TYPE, 16)
    draw.ellipse(rect(299, 350, 345, 406), outline=TYPE, width=round(16 * scale))
    return canvas


def main():
    packaging = ROOT / "packaging"
    packaging.mkdir(parents=True, exist_ok=True)
    full = draw_icon()
    high = packaging / "icon-4096.png"
    small = packaging / "icon.png"
    full.save(high, optimize=True)
    full.resize((512, 512), Image.Resampling.LANCZOS).save(small, optimize=True)
    print(high)
    print(small)


if __name__ == "__main__":
    main()
