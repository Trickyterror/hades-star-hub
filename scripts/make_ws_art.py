"""Draw the White Star signup art from the corp's own artwork: the banner, the brand icon,
and each corp's emblem (cut from the Φ emblem) with its level badge.

    python3 scripts/make_ws_art.py    # writes web/assets/ws-*.png (served by the website)

Deterministic (fixed random seed), so re-running gives the same files.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "assets"
ART = ROOT / "art"  # the corp's own artwork: fleet command scene and the Φ emblem
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
COND = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"
RED, GOLD, BLACK = (214, 40, 48), (240, 178, 60), (14, 12, 18)  # Titans colours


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


# Where each corp's own emblem sits in the Φ emblem (centre, hexagon radius), by art name.
CORP_HEXES = {"titans": (627, 218), "kitties": (281, 508), "nebulae": (973, 506), "raptor": (627, 947)}
HEX_R = 172


def ws_corps() -> list[dict]:
    """The signup corps from the deployment config (wsCorps: art, name, level)."""
    import json

    return json.loads((ROOT / "infra" / "cdk.json").read_text("utf-8"))["context"]["hshub"].get("wsCorps", [])


def corp_levels() -> dict[str, int]:
    """Corp levels for the badges, from the deployment config (wsCorps[].level)."""
    return {c["art"]: int(c["level"]) for c in ws_corps() if c.get("level")}


# Name colours on the nameplates (match the boards' accent colours).
NAME_COLORS = {
    "titans": (236, 64, 70),
    "kitties": (92, 184, 255),
    "nebulae": (244, 190, 60),
    "raptor": (246, 84, 132),
}


def soft_stars(w: int, h: int, seed: int) -> Image.Image:
    """A simple, faint starfield on transparent: it's a background, not the focus."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGBA", (w, h), (10, 12, 24, 150))
    d = ImageDraw.Draw(img)
    for _ in range(w * h // 900):
        x, y = rng.integers(0, w), rng.integers(0, h)
        a = int(60 + 140 * rng.random() ** 3)
        r = 1 if rng.random() < 0.9 else 2
        d.ellipse([x - r, y - r, x + r, y + r], fill=(220, 228, 255, a))
    return img


def nameplate(art: str, name: str, level: int | None) -> Image.Image:
    """The corp's name, large and in its colour, over faint stars, with its emblem."""
    w, h = 1000, 150
    img = soft_stars(w, h, sum(map(ord, art)))
    emb = hex_emblem(art, None).resize((120, 120), Image.LANCZOS)
    img.alpha_composite(emb, (24, 15))
    d = ImageDraw.Draw(img)
    color = NAME_COLORS.get(art, (240, 240, 250))
    size = 74
    font = ImageFont.truetype(BOLD, size)
    while d.textlength(name, font=font) > w - 200 and size > 40:
        size -= 4
        font = ImageFont.truetype(BOLD, size)
    y = (h - size) / 2 - 12
    for dx, dy in ((3, 3), (2, 2)):
        d.text((168 + dx, y + dy), name, font=font, fill=(0, 0, 0, 200))
    d.text((168, y), name, font=font, fill=(*color, 255))
    if level:
        small = ImageFont.truetype(COND, 26)
        spaced(d, (172, y + size + 14), f"CORP LEVEL {level}", small, (210, 215, 235), 3)
    return img


def hex_emblem(art: str, level: int | None) -> Image.Image:
    """The corp's emblem cut from the Φ emblem, with the in-game level badge bottom-right."""
    src = Image.open(ART / "titans-phi-emblem.png").convert("RGBA")
    cx, cy = CORP_HEXES[art]
    crop = src.crop((cx - HEX_R, cy - HEX_R, cx + HEX_R, cy + HEX_R))
    mask = Image.new("L", crop.size)
    pts = [
        (
            HEX_R + HEX_R * 0.98 * np.cos(np.pi / 3 * k - np.pi / 2),
            HEX_R + HEX_R * 0.98 * np.sin(np.pi / 3 * k - np.pi / 2),
        )
        for k in range(6)
    ]
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    crop.putalpha(mask)
    img = crop.resize((256, 256), Image.LANCZOS)
    if level:
        d = ImageDraw.Draw(img)
        font = ImageFont.truetype(BOLD, 44 if level < 10 else 40)
        box = (170, 178, 246, 246)
        d.rounded_rectangle(box, radius=14, fill=(12, 10, 14, 255))
        d.rounded_rectangle(
            (box[0] + 5, box[1] + 5, box[2] - 5, box[3] - 5), radius=10, fill=(232, 128, 40, 255)
        )
        text = str(level)
        w = d.textlength(text, font=font)
        d.text(((box[0] + box[2] - w) / 2, box[1] + 9), text, font=font, fill=(255, 245, 230, 255))
    return img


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
    levels = corp_levels()
    for name in CORP_HEXES:
        hex_emblem(name, levels.get(name)).save(OUT / f"ws-{name}.png")
    for c in ws_corps():
        nameplate(c["art"], c.get("name", c["art"]), c.get("level")).save(OUT / f"ws-name-{c['art']}.png")
    for f in sorted(OUT.glob("ws-*.png")):
        print(f.name, f.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
