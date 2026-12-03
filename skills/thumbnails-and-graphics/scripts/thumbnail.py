#!/usr/bin/env python3
"""Text-on-image thumbnails and quote cards (Pillow), plus optional HTML render.

    python thumbnail.py thumb out.png --title "I quit my job" --bg frame.jpg
    python thumbnail.py quote out.png --quote "Ship it." --author "Murali"
    python thumbnail.py html card.html out.png --size 1080x1080   # needs Playwright

Text is auto-fitted: wrapped and shrunk until it fits its box, with a thick
outline so it reads on any background and at phone size. Requires Pillow >= 10.1.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

_FONT_CANDIDATES = {
    True: [  # bold / display
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    False: [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
}


class GraphicsError(ValueError):
    """Bad input for a thumbnail or card."""


def find_font(bold: bool = True) -> str | None:
    """First installed font from a Windows/macOS/Linux shortlist."""
    for candidate in _FONT_CANDIDATES[bold]:
        if Path(candidate).is_file():
            return candidate
    return None


def _font(path: str | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _hex(color: str) -> tuple[int, int, int]:
    h = color.lstrip("#")
    if len(h) != 6:
        raise GraphicsError(f"Bad colour {color!r}; use #RRGGBB")
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError as exc:
        raise GraphicsError(f"Bad colour {color!r}") from exc


def wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: object, max_width: int
) -> list[str]:
    """Greedy word wrap by rendered width (a single long word stays whole)."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split():
            trial = f"{current} {word}".strip()
            if not current or draw.textlength(trial, font=font) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return [ln for ln in lines if ln]


@dataclass
class TextLayout:
    font_size: int
    lines: list[str]
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 of the rendered block


def fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path: str | None,
    box_w: int,
    box_h: int,
    *,
    max_size: int,
    min_size: int = 18,
    line_spacing: float = 1.08,
    max_lines: int = 4,
) -> tuple[int, list[str], int]:
    """Largest font size whose wrapped text fits ``box_w x box_h``.

    Returns ``(size, lines, line_height)``.
    """
    size = max_size
    while size >= min_size:
        font = _font(font_path, size)
        lines = wrap_text(draw, text, font, box_w)
        line_h = int(size * line_spacing)
        widest = max((draw.textlength(ln, font=font) for ln in lines), default=0)
        if len(lines) <= max_lines and line_h * len(lines) <= box_h and widest <= box_w:
            return size, lines, line_h
        size -= max(2, size // 12)
    font = _font(font_path, min_size)
    return min_size, wrap_text(draw, text, font, box_w), int(min_size * line_spacing)


def _draw_block(
    img: Image.Image,
    lines: list[str],
    font: object,
    line_h: int,
    x: int,
    y: int,
    align: str,
    box_w: int,
    fill: tuple[int, int, int],
    stroke: int,
    stroke_fill: tuple[int, int, int],
    accent_words: set[str] | None = None,
    accent: tuple[int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    draw = ImageDraw.Draw(img)
    x0, y0, x1 = 10**9, y, 0
    for i, line in enumerate(lines):
        width = draw.textlength(line, font=font)
        if align == "center":
            lx = x + (box_w - width) / 2
        elif align == "right":
            lx = x + box_w - width
        else:
            lx = x
        cx = lx
        for j, word in enumerate(line.split(" ")):
            token = word if j == 0 else " " + word
            color = (
                accent
                if accent
                and accent_words
                and word.strip(".,!?:").lower() in accent_words
                else fill
            )
            draw.text(
                (cx, y + i * line_h),
                token,
                font=font,
                fill=color,
                stroke_width=stroke,
                stroke_fill=stroke_fill,
            )
            cx += draw.textlength(token, font=font)
        x0, x1 = min(x0, int(lx)), max(x1, int(lx + width))
    return x0 - stroke, y0 - stroke, x1 + stroke, y + len(lines) * line_h + stroke


def _background(
    size: tuple[int, int], background: str | Path | None, color: str, darken: float
) -> Image.Image:
    if background:
        src = Path(background)
        if not src.is_file():
            raise GraphicsError(f"No such background image: {src}")
        with Image.open(src) as im:
            img = ImageOps.fit(im.convert("RGB"), size, Image.Resampling.LANCZOS)
        if darken > 0:
            img = ImageEnhance.Brightness(img).enhance(1.0 - min(darken, 0.9))
        return img
    top = _hex(color)
    bottom = tuple(max(0, int(c * 0.45)) for c in top)
    img = Image.new("RGB", size, top)
    draw = ImageDraw.Draw(img)
    for row in range(size[1]):  # vertical gradient
        t = row / max(1, size[1] - 1)
        draw.line(
            [(0, row), (size[0], row)],
            fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)),
        )
    return img


@dataclass
class RenderResult:
    path: str
    size: tuple[int, int]
    font_size: int
    lines: list[str]
    text_box: tuple[int, int, int, int]


def render_thumbnail(
    out: str | Path,
    *,
    title: str,
    subtitle: str = "",
    background: str | Path | None = None,
    bg_color: str = "#1E2A78",
    size: tuple[int, int] = (1280, 720),
    text_color: str = "#FFFFFF",
    accent: str = "#FFD400",
    accent_words: Sequence[str] = (),
    stroke_color: str = "#000000",
    side: str = "left",
    darken: float = 0.25,
    font: str | None = None,
    badge: str = "",
) -> RenderResult:
    """YouTube-style thumbnail: 3-5 big words on one side, optional badge.

    ``side`` = left | right | center decides where the text block sits (leave
    the other side for a face or product). ``accent_words`` are coloured with
    ``accent``.
    """
    if not title.strip():
        raise GraphicsError("title is empty")
    if side not in ("left", "right", "center"):
        raise GraphicsError("side must be left, right or center")
    w, h = size
    img = _background(size, background, bg_color, darken)
    font_path = font or find_font(bold=True)
    draw = ImageDraw.Draw(img)
    margin = int(w * 0.05)
    box_w = int(w * (0.9 if side == "center" else 0.55))
    box_h = int(h * (0.62 if subtitle else 0.8))
    fsize, lines, line_h = fit_text(
        draw, title.upper(), font_path, box_w, box_h, max_size=int(h * 0.2)
    )
    x = {"left": margin, "right": w - margin - box_w, "center": (w - box_w) // 2}[side]
    block_h = line_h * len(lines)
    sub_h = int(fsize * 0.45 * 1.3) if subtitle else 0
    y = (h - block_h - sub_h) // 2
    stroke = max(2, fsize // 12)
    text_box = _draw_block(
        img,
        lines,
        _font(font_path, fsize),
        line_h,
        x,
        y,
        side,
        box_w,
        _hex(text_color),
        stroke,
        _hex(stroke_color),
        {wd.lower() for wd in accent_words},
        _hex(accent),
    )
    if subtitle:
        ssize = max(18, int(fsize * 0.45))
        sfont = _font(font or find_font(bold=False), ssize)
        _draw_block(
            img,
            wrap_text(draw, subtitle, sfont, box_w)[:2],
            sfont,
            int(ssize * 1.2),
            x,
            y + block_h + ssize // 3,
            side,
            box_w,
            _hex(accent),
            max(1, ssize // 14),
            _hex(stroke_color),
        )
    if badge:
        bsize = int(h * 0.07)
        bfont = _font(font_path, bsize)
        pad = bsize // 3
        bw = int(draw.textlength(badge.upper(), font=bfont)) + 2 * pad
        bx = w - margin - bw if side != "right" else margin
        by = margin
        draw.rounded_rectangle(
            [bx, by, bx + bw, by + bsize + 2 * pad], radius=pad, fill=_hex(accent)
        )
        draw.text((bx + pad, by + pad // 2), badge.upper(), font=bfont, fill=(0, 0, 0))
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return RenderResult(str(out_path), img.size, fsize, lines, text_box)


def render_quote_card(
    out: str | Path,
    *,
    quote: str,
    author: str = "",
    size: tuple[int, int] = (1080, 1080),
    bg_color: str = "#111111",
    text_color: str = "#F5F5F5",
    accent: str = "#FFD400",
    background: str | Path | None = None,
    font: str | None = None,
) -> RenderResult:
    """Square (or 4:5) quote card for Instagram/LinkedIn carousels."""
    if not quote.strip():
        raise GraphicsError("quote is empty")
    w, h = size
    img = _background(size, background, bg_color, 0.55 if background else 0)
    if background:
        img = img.filter(ImageFilter.GaussianBlur(radius=6))
    draw = ImageDraw.Draw(img)
    margin = int(w * 0.1)
    box_w, box_h = w - 2 * margin, int(h * 0.6)
    font_path = font or find_font(bold=True)
    text = f"\u201c{quote.strip()}\u201d"
    fsize, lines, line_h = fit_text(
        draw, text, font_path, box_w, box_h, max_size=int(h * 0.09), max_lines=9
    )
    y = (h - line_h * len(lines)) // 2 - int(h * 0.04)
    draw.rectangle(
        [margin, y - int(h * 0.05), margin + int(w * 0.12), y - int(h * 0.04)],
        fill=_hex(accent),
    )
    box = _draw_block(
        img,
        lines,
        _font(font_path, fsize),
        line_h,
        margin,
        y,
        "left",
        box_w,
        _hex(text_color),
        0,
        (0, 0, 0),
    )
    if author:
        afont = _font(font or find_font(bold=False), max(18, int(fsize * 0.5)))
        draw.text(
            (margin, box[3] + int(h * 0.04)),
            f"\u2014 {author}",
            font=afont,
            fill=_hex(accent),
        )
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return RenderResult(str(out_path), img.size, fsize, lines, box)


def render_html(html: str | Path, out: str | Path, size: tuple[int, int]) -> str:
    """Screenshot an HTML file or string at ``size`` with Playwright (Chromium).

    Use for layouts Pillow cannot do well (rich typography, emoji, gradients).
    Install: ``pip install playwright && playwright install chromium``.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise GraphicsError(
            "HTML rendering needs Playwright: pip install playwright && "
            "playwright install chromium"
        ) from exc
    source = (
        Path(html) if isinstance(html, Path) or str(html).endswith(".html") else None
    )
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        if source is not None:
            page.goto(source.resolve().as_uri())
        else:
            page.set_content(str(html))
        page.screenshot(path=str(out_path), full_page=False)
        browser.close()
    return str(out_path)


def _size(text: str) -> tuple[int, int]:
    w, _, h = text.lower().partition("x")
    try:
        return int(w), int(h)
    except ValueError as exc:
        raise GraphicsError(f"Bad size {text!r}; use WIDTHxHEIGHT") from exc


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="thumbnail.py", description=__doc__.split("\n")[0]
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("thumb", help="YouTube/Shorts thumbnail")
    p.add_argument("out")
    p.add_argument("--title", required=True)
    p.add_argument("--subtitle", default="")
    p.add_argument("--bg", help="background image (e.g. an extracted frame)")
    p.add_argument("--bg-color", default="#1E2A78")
    p.add_argument("--size", default="1280x720")
    p.add_argument("--side", default="left", choices=["left", "right", "center"])
    p.add_argument("--accent", default="#FFD400")
    p.add_argument("--accent-words", default="", help="comma-separated")
    p.add_argument("--badge", default="")
    p.add_argument("--font")
    p = sub.add_parser("quote", help="quote card")
    p.add_argument("out")
    p.add_argument("--quote", required=True)
    p.add_argument("--author", default="")
    p.add_argument("--size", default="1080x1080")
    p.add_argument("--bg")
    p.add_argument("--bg-color", default="#111111")
    p.add_argument("--accent", default="#FFD400")
    p.add_argument("--font")
    p = sub.add_parser("html", help="render an HTML file to PNG (Playwright)")
    p.add_argument("html")
    p.add_argument("out")
    p.add_argument("--size", default="1080x1080")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "thumb":
            r: object = render_thumbnail(
                a.out,
                title=a.title,
                subtitle=a.subtitle,
                background=a.bg,
                bg_color=a.bg_color,
                size=_size(a.size),
                side=a.side,
                accent=a.accent,
                accent_words=[w for w in a.accent_words.split(",") if w],
                badge=a.badge,
                font=a.font,
            )
        elif a.cmd == "quote":
            r = render_quote_card(
                a.out,
                quote=a.quote,
                author=a.author,
                size=_size(a.size),
                background=a.bg,
                bg_color=a.bg_color,
                accent=a.accent,
                font=a.font,
            )
        else:
            r = {"path": render_html(Path(a.html), a.out, _size(a.size))}
    except (GraphicsError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(asdict(r) if isinstance(r, RenderResult) else r, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
