"""Draw the White Star signup art: a starfield banner and a planet emblem per corp.

    python3 scripts/make_ws_art.py    # writes web/assets/ws-*.png (served by the website)

Deterministic (fixed random seed), so re-running gives the same files.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "assets"
ART = ROOT / "art"  # the corp's own artwork: fleet command scene and the Φ emblem
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
COND = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"

# Emblem colours (the boards' accent colours are in hshub.ws_signups.ART_COLORS).
RED, GOLD, BLACK = (214, 40, 48), (240, 178, 60), (14, 12, 18)
EMBLEMS = {
    "titans": ((226, 58, 64), (70, 12, 16)),  # Titans red (their own emblem is drawn separately)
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


def ws_space(s: int, rng: np.random.Generator) -> Image.Image:
    """A White Star as seen in game: teal nebula swirl, hex grid, glowing core, purple motes."""
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32) / s - 0.5
    r = np.sqrt(xx * xx + yy * yy)
    ang = np.arctan2(yy, xx)
    swirl = 0.5 + 0.5 * np.sin(ang * 3 + r * 22)
    base = np.dstack(
        [14 + 20 * swirl * np.exp(-r * 3), 28 + 60 * swirl * np.exp(-r * 3), 40 + 70 * swirl * np.exp(-r * 3)]
    )
    core = np.exp(-((r / 0.06) ** 2))[..., None] * np.array([210, 240, 250], np.float32)
    img = np.clip(base + core, 0, 255)
    img[np.exp(-((r / 0.022) ** 2)) > 0.5] = 0  # the dark centre
    out = Image.fromarray(img.astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(out)
    size = s / 7
    for row in range(-1, 9):
        for col in range(-1, 9):
            cx = col * size * 1.5
            cy = row * size * 1.732 + (size * 0.866 if col % 2 else 0)
            pts = [(cx + size * np.cos(np.pi / 3 * k), cy + size * np.sin(np.pi / 3 * k)) for k in range(6)]
            d.polygon(pts, outline=(120, 170, 190, 40))
    for _ in range(40):
        x, y = rng.integers(0, s, 2)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(160, 110, 255, 200))
    return out.filter(ImageFilter.GaussianBlur(0.4))


def four_point_star(d: ImageDraw.ImageDraw, c: tuple[float, float], r: float, fill: tuple[int, ...]) -> None:
    """The Titans' red star: four long points with short diagonals."""
    x, y = c
    pts = []
    for k in range(8):
        a = np.pi / 4 * k - np.pi / 2
        rr = r if k % 2 == 0 else r * 0.28
        pts.append((x + rr * np.cos(a), y + rr * np.sin(a)))
    d.polygon(pts, fill=fill)


def hexagon(c: tuple[float, float], r: float) -> list[tuple[float, float]]:
    return [
        (c[0] + r * np.cos(np.pi / 3 * k + np.pi / 6), c[1] + r * np.sin(np.pi / 3 * k + np.pi / 6))
        for k in range(6)
    ]


def titans_emblem() -> Image.Image:
    """Black hexagon, gold rim, the red four-point star: the Titans mark."""
    s = 256
    img = Image.new("RGBA", (s, s))
    d = ImageDraw.Draw(img)
    d.polygon(hexagon((s / 2, s / 2), 124), fill=GOLD)
    d.polygon(hexagon((s / 2, s / 2), 114), fill=BLACK)
    glowl = Image.new("RGBA", (s, s))
    four_point_star(ImageDraw.Draw(glowl), (s / 2, s / 2), 92, (*RED, 255))
    img.alpha_composite(glowl.filter(ImageFilter.GaussianBlur(10)))
    four_point_star(d, (s / 2, s / 2), 92, (*RED, 255))
    four_point_star(d, (s / 2, s / 2), 40, (255, 110, 110, 255))
    return img


def corp_emblem(light: tuple[int, int, int], dark: tuple[int, int, int], seed: int) -> Image.Image:
    """A corp's planet over an in-game White Star backdrop, in a hexagon."""
    s = 256
    rng = np.random.default_rng(seed)
    bg = ws_space(s, rng)
    p = planet(s, light, dark, ring=True)
    bg.alpha_composite(p)
    mask = Image.new("L", (s, s))
    ImageDraw.Draw(mask).polygon(hexagon((s / 2, s / 2), 126), fill=255)
    rim = Image.new("RGBA", (s, s))
    ImageDraw.Draw(rim).polygon(hexagon((s / 2, s / 2), 126), outline=(*light, 255), width=6)
    bg.putalpha(mask)
    bg.alpha_composite(rim)
    return bg


def titans_banner() -> Image.Image:
    """The corp's fleet-command art (ships, planet and battle map; no faces) with the title."""
    w, h = 1200, 300
    src = Image.open(ART / "titans-fleet-command.png").convert("RGB")
    crop = src.crop((640, 30, 1672, 288)).resize((w, h), Image.LANCZOS)
    # darken the left so the title reads, keep the ships bright on the right
    shade = np.clip(np.linspace(0.12, 1.0, w) ** 0.8, 0, 1)[None, :, None]
    img = Image.fromarray((np.asarray(crop, np.float32) * shade).astype(np.uint8))
    d = ImageDraw.Draw(img)
    big = ImageFont.truetype(BOLD, 62)
    sub = ImageFont.truetype(BOLD, 46)
    small = ImageFont.truetype(COND, 22)
    emblem = Image.open(ART / "titans-phi-emblem.png").convert("RGBA").resize((210, 210), Image.LANCZOS)
    img.paste(emblem, (34, 45), emblem)
    for dx, dy in ((3, 3), (0, 0)):  # drop shadow, then the text
        col = BLACK if dx else None
        spaced(d, (268 + dx, 64 + dy), "TITANS OF TERROR", big, col or (245, 245, 250), 3)
        spaced(d, (270 + dx, 140 + dy), "WHITE STAR COMMAND", sub, col or GOLD, 4)
    d.rectangle([270, 206, 860, 210], fill=RED)
    spaced(d, (270, 222), "SIGN UPS  ·  ROSTERS  ·  KRONOS & GAIA", small, (225, 225, 235), 3)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    titans_banner().save(OUT / "ws-banner.png", optimize=False)
    Image.open(ART / "titans-phi-emblem.png").convert("RGBA").resize((256, 256), Image.LANCZOS).save(
        OUT / "ws-brand.png"
    )
    titans_emblem().save(OUT / "ws-titans.png")
    for i, (name, (light, dark)) in enumerate(EMBLEMS.items()):
        if name != "titans":
            corp_emblem(light, dark, i).save(OUT / f"ws-{name}.png")
    for f in sorted(OUT.glob("ws-*.png")):
        print(f.name, f.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
