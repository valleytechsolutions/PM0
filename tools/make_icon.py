#!/usr/bin/env python3
"""Render the PM0 black and gold crown to 4096- and 512-pixel PNGs.

The geometry matches ``packaging/icon.svg`` and uses Pillow only. It has no
font or network dependency, so generated assets are reproducible on Linux.
"""

from pathlib import Path
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
BLACK = "#090A0B"
GOLD = "#F2BE58"
SHADOW = "#A66B20"
HIGHLIGHT = "#FFE3A5"


def quadratic(start, control, end, steps=80):
    for i in range(steps + 1):
        t = i / steps
        yield ((1 - t) ** 2 * start[0] + 2 * (1 - t) * t * control[0] + t**2 * end[0],
               (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * control[1] + t**2 * end[1])


def draw_icon(size=4096):
    scale = size / 512
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def pt(x, y):
        return round(x * scale), round(y * scale)

    def box(x0, y0, x1, y1):
        return (*pt(x0, y0), *pt(x1, y1))

    def stroke(points, color, width):
        draw.line([pt(*p) for p in points], fill=color, width=round(width * scale), joint="curve")

    draw.rounded_rectangle(box(16, 16, 496, 496), radius=round(88 * scale), fill=BLACK)
    draw.rounded_rectangle(box(26, 26, 486, 486), radius=round(78 * scale),
                           outline="#9D6A24", width=round(5 * scale))
    crown = [(91, 164), (135, 242), (169, 132), (213, 217), (256, 94),
             (299, 217), (343, 132), (377, 242), (421, 164), (392, 315)]
    crown += list(quadratic((392, 315), (256, 345), (120, 315)))[1:]
    draw.polygon([pt(*p) for p in crown], fill=GOLD)
    stroke(crown + [crown[0]], SHADOW, 7)
    draw.polygon([pt(*p) for p in ((256, 99), (299, 217), (256, 280))], fill="#E2A641")
    stroke(list(quadratic((122, 288), (256, 313), (390, 288))), BLACK, 13)
    stroke(list(quadratic((126, 318), (256, 344), (386, 318))), HIGHLIGHT, 6)

    # Geometric PM0 lettering stays legible at APPLaunch's small icon size.
    draw.rounded_rectangle(box(151, 360, 209, 410), radius=round(24 * scale), fill=GOLD)
    draw.rectangle(box(151, 360, 170, 429), fill=GOLD)
    draw.rounded_rectangle(box(170, 377, 190, 394), radius=round(8 * scale), fill=BLACK)
    m = ((224, 429), (224, 360), (243, 360), (256, 382), (269, 360),
         (288, 360), (288, 429), (269, 429), (269, 392), (256, 414),
         (243, 392), (243, 429))
    draw.polygon([pt(*p) for p in m], fill=GOLD)
    draw.ellipse(box(309, 359.5, 365, 429.5), fill=GOLD)
    draw.ellipse(box(327, 376.5, 347, 412.5), fill=BLACK)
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
