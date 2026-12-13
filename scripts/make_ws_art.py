"""Draw the White Star signup art: a starfield banner and a planet emblem per corp.

    python3 scripts/make_ws_art.py    # writes web/assets/ws-*.png (served by the website)

Deterministic (fixed random seed), so re-running gives the same files.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "web" / "assets"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
COND = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"

# Emblem colours (also the boards' accent colours in hshub.ws_signups.CORP_COLORS).
EMBLEMS = {
    "titans": ((244, 179, 64), (120, 52, 18)),  # gold
    "kitties": ((236, 104, 196), (88, 24, 96)),  # magenta
    "nebulae": ((64, 210, 214), (14, 64, 92)),  # teal
    "raptor": ((232, 76, 61), (84, 16, 20)),  # red
}


def starfield(w: int, h: int, rng: np.random.Generator, density: float) -> np.ndarray:
    img = np.zeros((h, w, 3), np.float32)
    # deep-space gradient
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    img[..., 0] = 6 + 10 * x
    img[..., 1] = 8 + 6 * y
    img[..., 2] = 22 + 26 * (1 - y) * x
    # nebula: a few soft coloured clouds
    for cx, cy, r, col in [
        (0.30, 0.55, 0.38, (110, 40, 170)),
        (0.55, 0.30, 0.30, (30, 80, 190)),
        (0.18, 0.20, 0.22, (170, 50, 120)),
        (0.70, 0.75, 0.26, (40, 120, 170)),
    ]:
        d = ((x - cx) ** 2 * (w / h) ** 2 + (y - cy) ** 2) / (r * r)
        cloud = np.exp(-d * 2.2)[..., None] * (0.6 + 0.4 * rng.random((h, w, 1)) ** 3)
        img += cloud * np.array(col, np.float32) * 0.95
    # stars
    n = int(w * h * density)
    ys, xs = rng.integers(0, h, n), rng.integers(0, w, n)
    b = rng.random(n) ** 3 * 255
    tint = rng.choice([[1, 1, 1], [0.8, 0.9, 1], [1, 0.9, 0.8]], n)
    img[ys, xs] = np.maximum(img[ys, xs], b[:, None] * tint)
    return img


def glow(
    img: Image.Image, xy: tuple[int, int], radius: int, color: tuple[int, int, int], spikes: bool
) -> Image.Image:
    layer = Image.new("RGB", img.size)
    d = ImageDraw.Draw(layer)
    x, y = xy
    d.ellipse([x - radius, y - radius, x + radius, y + radius], fill=color)
    if spikes:
        d.line([x - radius * 9, y, x + radius * 9, y], fill=color, width=max(2, radius // 4))
        d.line([x, y - radius * 6, x, y + radius * 6], fill=color, width=max(2, radius // 4))
    halo = layer.filter(ImageFilter.GaussianBlur(radius * 2.2))
    core = layer.filter(ImageFilter.GaussianBlur(radius * 0.35))
    out = np.asarray(img, np.float32) + np.asarray(halo, np.float32) * 1.6 + np.asarray(core, np.float32)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def planet(size: int, light: tuple[int, int, int], dark: tuple[int, int, int], ring: bool) -> Image.Image:
    """A lit planet with soft bands and (optionally) a ring, on a transparent background."""
    s = size
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    c, r = s / 2, s * 0.30
    dx, dy = (xx - c) / r, (yy - c) / r
    inside = dx * dx + dy * dy <= 1
    z = np.sqrt(np.clip(1 - dx * dx - dy * dy, 0, 1))
    lit = np.clip(-0.55 * dx - 0.45 * dy + 0.70 * z, 0, 1) ** 0.9
    bands = 0.5 + 0.5 * np.sin(dy * 11 + np.sin(dx * 3) * 0.8)
    mix = np.clip(lit * (0.75 + 0.25 * bands), 0, 1)[..., None]
    rgb = np.array(dark, np.float32) * (1 - mix) + np.array(light, np.float32) * mix
    alpha = inside.astype(np.float32) * 255
    rim = np.clip(1 - np.abs(np.sqrt(dx * dx + dy * dy) - 1) * 14, 0, 1)[..., None]
    rgb = rgb + rim * np.array(light, np.float32) * 0.6
    img = Image.fromarray(np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8), "RGBA")
    if ring:
        ringl = Image.new("RGBA", (s, s))
        d = ImageDraw.Draw(ringl)
        for i, a in enumerate((150, 110, 70)):
            w = s * (0.47 - i * 0.03)
            h = s * (0.12 - i * 0.008)
            d.ellipse([c - w, c - h, c + w, c + h], outline=(*light, a), width=max(2, s // 90))
        ringl = ringl.rotate(-18, resample=Image.BICUBIC, center=(c, c))
        back = ringl.crop((0, 0, s, int(c)))  # the far half of the ring goes behind the planet
        out = Image.new("RGBA", (s, s))
        out.alpha_composite(back, (0, 0))
        out.alpha_composite(img)
        front = ringl.crop((0, int(c), s, s))
        out.alpha_composite(front, (0, int(c)))
        img = out
    return img


def spaced(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    spacing: float,
) -> None:
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + spacing


def banner() -> Image.Image:
    rng = np.random.default_rng(7)
    w, h = 1200, 300
    img = Image.fromarray(np.clip(starfield(w, h, rng, 0.004), 0, 255).astype(np.uint8))
    img = glow(img, (770, 70), 7, (235, 240, 255), spikes=True)  # the white star
    p = planet(330, (244, 179, 64), (70, 30, 12), ring=True)
    img.paste(p, (880, -15), p)
    d = ImageDraw.Draw(img)
    title = ImageFont.truetype(BOLD, 64)
    sub = ImageFont.truetype(COND, 30)
    small = ImageFont.truetype(COND, 22)
    d.text((60, 74), "Ф", font=ImageFont.truetype(BOLD, 118), fill=(244, 179, 64))
    spaced(d, (196, 82), "WHITE STAR", title, (238, 242, 255), 6)
    spaced(d, (196, 150), "COMMAND", title, (244, 179, 64), 6)
    d.line([(64, 232), (700, 232)], fill=(244, 179, 64), width=2)
    spaced(d, (64, 244), "Ƭιтαηѕ Ф тєʀʀσƦ  ·  SIGN UPS  ·  ROSTERS", sub, (190, 200, 230), 1.5)
    spaced(d, (64, 28), "HADES' STAR · CORP OPERATIONS", small, (140, 160, 210), 3)
    return img


def emblem(light: tuple[int, int, int], dark: tuple[int, int, int]) -> Image.Image:
    rng = np.random.default_rng(sum(light))
    s = 256
    bg = Image.fromarray(np.clip(starfield(s, s, rng, 0.006) * 0.8, 0, 255).astype(np.uint8)).convert("RGBA")
    mask = Image.new("L", (s, s))
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=48, fill=255)
    p = planet(s, light, dark, ring=True)
    bg.alpha_composite(p)
    bg.putalpha(mask)
    return bg


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    banner().save(OUT / "ws-banner.png")
    for name, (light, dark) in EMBLEMS.items():
        emblem(light, dark).save(OUT / f"ws-{name}.png")
    for f in sorted(OUT.glob("ws-*.png")):
        print(f.name, f.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
