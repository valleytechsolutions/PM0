#!/usr/bin/env python3
"""Render PM0's geometric crown as crisp 4096- and 512-pixel PNGs.

The coordinates match packaging/icon.svg. Drawing at each native size avoids
the softness introduced by downsampling a large PNG for the launcher icon.
"""

from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
BLACK = "#080808"
GOLD = "#F5B72E"


def draw_icon(size=4096):
    scale = size / 512
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def point(x, y):
        return round(x * scale), round(y * scale)

    def box(x0, y0, x1, y1):
        return (*point(x0, y0), *point(x1, y1))

    def polygon(points, color):
        draw.polygon([point(*p) for p in points], fill=color)

    draw.rounded_rectangle(box(8, 8, 503, 503), radius=round(46 * scale), fill=BLACK)
    draw.rounded_rectangle(
        box(17, 17, 494, 494),
        radius=round(38 * scale),
        outline=GOLD,
        width=round(9 * scale),
    )

    # A flat three-point crown directly joins the framed PM0 nameplate.
    polygon(
        ((62, 151), (170, 222), (256, 78), (342, 222),
         (450, 151), (417, 308), (95, 308)),
        GOLD,
    )
    draw.rectangle(box(87, 292, 425, 438), fill=BLACK)
    draw.rectangle(box(102, 311, 410, 424), fill=GOLD)

    # Black geometric lettering has no font dependency and scales cleanly.
    polygon(
        ((128, 329), (179, 329), (199, 337), (208, 352),
         (208, 370), (198, 385), (179, 391), (151, 391),
         (151, 407), (128, 407)),
        BLACK,
    )
    polygon(
        ((151, 347), (179, 347), (186, 350), (188, 355),
         (188, 365), (185, 371), (178, 374), (151, 374)),
        GOLD,
    )
    polygon(
        ((220, 407), (220, 329), (244, 329), (256, 357),
         (268, 329), (292, 329), (292, 407), (271, 407),
         (271, 370), (256, 395), (241, 370), (241, 407)),
        BLACK,
    )
    draw.ellipse(box(307, 328, 386, 409), fill=BLACK)
    draw.ellipse(box(332, 348, 361, 389), fill=GOLD)
    draw.line(
        (point(329, 392), point(364, 345)),
        fill=BLACK,
        width=round(10 * scale),
    )
    return canvas


def main():
    packaging = ROOT / "packaging"
    packaging.mkdir(parents=True, exist_ok=True)
    high = packaging / "icon-4096.png"
    launcher = packaging / "icon.png"
    draw_icon(4096).save(high, optimize=True)
    draw_icon(512).save(launcher, optimize=True)
    print(high)
    print(launcher)


if __name__ == "__main__":
    main()
