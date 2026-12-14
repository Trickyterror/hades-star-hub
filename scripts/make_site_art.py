"""Build the website's art from the corp's own artwork (art/): a wide hero image and a
tiling starfield for the page background. Deterministic; rerun after changing the art.
    python3 scripts/make_site_art.py
"""

from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "assets"


def hero() -> None:
    src = Image.open(ROOT / "art" / "titans-fleet-command.png").convert("RGB")
    w, h = src.size
    crop = src.crop((int(w * 0.47), 0, w, int(h * 0.44)))  # the fleet over the planet
    crop = crop.resize((1600, int(1600 * crop.height / crop.width)), Image.LANCZOS)
    crop = ImageEnhance.Brightness(crop).enhance(0.72)
    # Fade to the page colour on the left (where the title sits) and at the bottom.
    shade = Image.new("L", crop.size, 0)
    d = ImageDraw.Draw(shade)
    for x in range(crop.width):
        a = max(0.0, 1 - x / (crop.width * 0.58))
        d.line([(x, 0), (x, crop.height)], fill=int(250 * a**0.9))
    bottom = Image.new("L", crop.size, 0)
    d = ImageDraw.Draw(bottom)
    for y in range(crop.height):
        a = max(0.0, (y - crop.height * 0.55) / (crop.height * 0.45))
        d.line([(0, y), (crop.width, y)], fill=int(255 * a**1.6))
    from PIL import ImageChops

    mask = ImageChops.lighter(shade, bottom)
    bg = Image.new("RGB", crop.size, (7, 9, 18))
    Image.composite(bg, crop, mask).save(OUT / "hero.jpg", quality=80, optimize=True, progressive=True)


def stars() -> None:
    rnd = random.Random(7)  # noqa: S311 - star positions, not security
    size = 640
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for _ in range(260):
        x, y = rnd.randrange(size), rnd.randrange(size)
        a = rnd.choice([60, 90, 120, 160, 210])
        tint = rnd.choice([(255, 255, 255), (200, 215, 255), (255, 225, 205)])
        r = 1 if rnd.random() < 0.9 else 1.6
        d.ellipse([x - r, y - r, x + r, y + r], fill=(*tint, a))
    glow = img.filter(ImageFilter.GaussianBlur(1.2))
    Image.alpha_composite(glow, img).save(OUT / "stars.png")


if __name__ == "__main__":
    hero()
    stars()
