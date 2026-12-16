"""Draws the Red Star Event scoreboard as images (Titans themed), so it reads the same on
phones and desktop: Discord scales an embed's image to the screen, where text tables wrap.

Fonts: DejaVu Sans Bold, with GNU Unifont for characters DejaVu lacks (CJK, Thai, circled
letters...). The build bundles both from Ubuntu's font packages into hshub/fonts (see
scripts/build_lambda.sh); without them, Pillow's own font is used.
"""

from __future__ import annotations

import bisect
import io
import json
import random
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# Bump when the drawing changes, so boards are redrawn even if no score has.
RENDER_VERSION = "3"  # 2: download-as-text button; 3: corp totals at the top
HERE = Path(__file__).parent
FONT_DIRS = [
    HERE / "fonts",
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/opentype/unifont"),
]
W = 900
ROW_H = 46
ROWS_PER_IMAGE = 20
PAD = 28
BG = (7, 9, 15)
GOLD = (240, 178, 50)
RED = (214, 40, 48)
WHITE = (236, 240, 248)
MUTED = (143, 155, 179)
MEDAL = {1: (240, 196, 64), 2: (196, 204, 216), 3: (205, 127, 50)}
CORP_COLOR = {
    "titans": (217, 52, 59),
    "kitties": (47, 150, 240),
    "nebulae": (200, 144, 12),
    "raptor": (232, 106, 168),
}
# Column x positions (left edges), and the points column's right edge.
X_RANK, X_NAME, X_CORP, X_LEVEL, X_RS, X_POINTS_R = PAD, 92, 430, 590, 690, W - PAD

FontT = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _find(name: str) -> Path | None:
    return next((d / name for d in FONT_DIRS if (d / name).is_file()), None)


@lru_cache(maxsize=16)
def font(size: int, fallback: bool = False) -> FontT:
    """DejaVu Sans Bold, or (fallback) Unifont; Pillow's font if neither is installed."""
    names = ["unifont.otf", "unifont_upper.otf"] if fallback else ["DejaVuSans-Bold.ttf"]
    path = _find(names[0])
    if path is None:
        return ImageFont.load_default(size)
    return ImageFont.truetype(str(path), size)


@lru_cache(maxsize=1)
def _dejavu_ranges() -> tuple[list[int], list[int]]:
    raw = json.loads((HERE / "data" / "rse" / "dejavu_bold_coverage.json").read_text())
    return [a for a, _ in raw["ranges"]], [b for _, b in raw["ranges"]]


def in_dejavu(ch: str) -> bool:
    starts, ends = _dejavu_ranges()
    i = bisect.bisect_right(starts, ord(ch)) - 1
    return i >= 0 and ord(ch) <= ends[i]


def runs(text: str) -> list[tuple[str, bool]]:
    """Split text into runs drawn by DejaVu (False) or the fallback font (True)."""
    out: list[tuple[str, bool]] = []
    for ch in text:
        fb = not in_dejavu(ch) and _find("unifont.otf") is not None
        if out and out[-1][1] == fb:
            out[-1] = (out[-1][0] + ch, fb)
        else:
            out.append((ch, fb))
    return out


def text_width(text: str, size: int) -> float:
    return sum(font(size, fb).getlength(t) for t, fb in runs(text))


def draw_text(
    d: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, size: int, fill: tuple[int, ...]
) -> None:
    x, y = xy
    for t, fb in runs(text):
        f = font(size, fb)
        d.text((x, y + (2 if fb else 0)), t, font=f, fill=fill, anchor="ls")
        x += f.getlength(t)


def fit(text: str, size: int, max_w: float) -> str:
    text = "".join(c for c in text if c.isprintable()).strip() or "(no name)"
    if text_width(text, size) <= max_w:
        return text
    while text and text_width(text + "…", size) > max_w:
        text = text[:-1]
    return text + "…"


@lru_cache(maxsize=8)
def _background(h: int) -> Image.Image:
    """Deep space: a navy gradient, a faint red nebula, and a deterministic starfield."""
    img = Image.new("RGB", (W, h), BG)
    px = img.load()
    if px is None:
        return img
    for y in range(h):
        for x in range(0, W, 4):  # a soft glow, top right and bottom left
            gx = max(0.0, 1 - ((x - W * 0.85) ** 2 + (y - 60) ** 2) / 260_000)
            rx = max(0.0, 1 - ((x - W * 0.1) ** 2 + (y - h * 0.9) ** 2) / 300_000)
            c = (int(7 + 30 * gx + 34 * rx), int(9 + 14 * gx + 6 * rx), int(15 + 60 * gx + 10 * rx))
            for k in range(4):
                if x + k < W:
                    px[x + k, y] = c
    d = ImageDraw.Draw(img)
    rnd = random.Random(h)  # noqa: S311  # nosec B311 - star positions, not security
    for _ in range(W * h // 2200):
        x, y, a = rnd.randrange(W), rnd.randrange(h), rnd.choice((70, 110, 150, 200))
        d.point((x, y), fill=(a, a, min(255, a + 30)))
    return img


@lru_cache(maxsize=1)
def _emblem() -> Image.Image:
    return (
        Image.open(HERE / "data" / "rse" / "emblem.png")
        .convert("RGBA")
        .resize((132, 132), Image.Resampling.LANCZOS)
    )


def _pill(d: ImageDraw.ImageDraw, x: int, y: int, text: str, color: tuple[int, int, int]) -> int:
    w = int(text_width(text, 17)) + 26
    d.rounded_rectangle([x, y, x + w, y + 30], radius=15, fill=color)
    draw_text(d, (x + 13, y + 22), text, 17, (255, 255, 255) if color != GOLD else (30, 22, 4))
    return w


def _header(d: ImageDraw.ImageDraw, img: Image.Image, info: dict[str, Any]) -> int:
    img.paste(_emblem(), (PAD - 6, 18), _emblem())
    x = PAD + 140
    draw_text(d, (x, 52), "TITANS OF TERROR", 20, MUTED)
    draw_text(d, (x, 92), "RED STAR EVENT", 36, WHITE)
    draw_text(d, (x, 132), f"SEASON {info['season']}", 30, GOLD)
    px = x
    px += (
        _pill(
            d, px, 146, "FINAL STANDINGS" if info["final"] else "● LIVE TALLY", GOLD if info["final"] else RED
        )
        + 10
    )
    draw_text(d, (px + 4, 168), info["dates"], 18, MUTED)
    stats = [
        ("PILOTS", f"{info['pilots']:,}"),
        ("RED STARS", f"{info['runs']:,}"),
        ("POINTS", f"{info['total']:,}"),
    ]
    for i, (label, value) in enumerate(stats):
        y = 44 + i * 46
        draw_text(d, (W - PAD - text_width(value, 24), y + 6), value, 24, WHITE if i < 2 else GOLD)
        draw_text(d, (W - PAD - text_width(label, 13), y + 24), label, 13, MUTED)
    d.rectangle([PAD, 196, W - PAD, 199], fill=RED)
    return 206


def _columns(d: ImageDraw.ImageDraw, y: int) -> int:
    for x, label in ((X_RANK, "#"), (X_NAME, "MEMBER"), (X_CORP, "CORP"), (X_LEVEL, "LEVEL"), (X_RS, "RS")):
        draw_text(d, (x, y + 24), label, 14, MUTED)
    draw_text(d, (X_POINTS_R - text_width("POINTS", 14), y + 24), "POINTS", 14, MUTED)
    return y + 34


def _row(
    d: ImageDraw.ImageDraw, y: int, rank: int, r: dict[str, Any], corp: tuple[str, str], shade: bool
) -> None:
    if shade:
        d.rectangle([PAD - 8, y, W - PAD + 8, y + ROW_H - 2], fill=(18, 22, 36))
    base = y + 31
    if rank in MEDAL:
        d.ellipse([X_RANK - 2, y + 7, X_RANK + 34, y + 43], fill=MEDAL[rank])
        draw_text(d, (X_RANK + 16 - text_width(str(rank), 20) / 2, base), str(rank), 20, (25, 20, 8))
    else:
        draw_text(d, (X_RANK + 34 - text_width(str(rank), 20), base), str(rank), 20, MUTED)
    draw_text(d, (X_NAME, base), fit(r["name"] or "(no name)", 22, X_CORP - X_NAME - 14), 22, WHITE)
    label, art = corp
    color = CORP_COLOR.get(art, (110, 118, 138))
    d.rounded_rectangle([X_CORP, y + 14, X_CORP + 8, y + 34], radius=3, fill=color)
    draw_text(d, (X_CORP + 16, base), fit(label, 18, X_LEVEL - X_CORP - 28), 18, WHITE)
    level = r.get("main_level") or "–"
    dark = level.startswith("D")
    lw = text_width(level, 16) + 16
    d.rounded_rectangle(
        [X_LEVEL, y + 10, X_LEVEL + lw, y + 38], radius=6, fill=(90, 18, 30) if dark else (40, 46, 64)
    )
    draw_text(d, (X_LEVEL + 8, base - 2), level, 16, (255, 155, 179) if dark else WHITE)
    rs = str(int(r.get("runs") or 0))
    draw_text(d, (X_RS + 22 - text_width(rs, 20) / 2, base), rs, 20, WHITE)
    pts = f"{int(r['points']):,}"
    draw_text(d, (X_POINTS_R - text_width(pts, 22), base), pts, 22, GOLD)


def page(
    rows: list[tuple[int, dict[str, Any]]],
    corps: dict[str, tuple[str, str]],
    info: dict[str, Any],
    *,
    first: bool,
    cutoff_after: int | None,
    empty_text: str = "",
) -> bytes:
    """One scoreboard image: the header (first page), the column titles, up to 20 rows, and
    the top-40 cutoff line under rank `cutoff_after` when it falls on this page."""
    h = (206 if first else 72) + 34 + max(1, len(rows)) * ROW_H + (50 if cutoff_after else 0) + 16
    img = _background(h).copy()
    d = ImageDraw.Draw(img)
    if first:
        y = _header(d, img, info)
    else:
        title = f"RANKS {rows[0][0]}–{rows[-1][0]}" if rows else "RANKS"
        draw_text(d, (PAD, 44), f"SEASON {info['season']}  ·  {title}", 22, GOLD)
        d.rectangle([PAD, 58, W - PAD, 60], fill=RED)
        y = 66
    y = _columns(d, y)
    if not rows:
        draw_text(d, (PAD, y + 31), empty_text, 20, MUTED)
    for i, (rank, r) in enumerate(rows):
        _row(d, y, rank, r, corps.get(r.get("main_corporation_id") or "", ("–", "")), i % 2 == 1)
        y += ROW_H
        if cutoff_after == rank:
            d.rectangle([PAD, y + 22, W - PAD, y + 24], fill=RED)
            label = "  TOP 40 CUTOFF  "
            lw = text_width(label, 16)
            d.rectangle([(W - lw) / 2 - 6, y + 10, (W + lw) / 2 + 6, y + 36], fill=BG)
            draw_text(d, ((W - lw) / 2, y + 29), label, 16, GOLD)
            y += 50
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=False)
    return out.getvalue()
