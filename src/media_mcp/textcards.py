"""Text overlays (titles, CTA, URL, captions) rendered as transparent full-frame PNGs with a bundled OFL font."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(__file__).parent / "fonts"
FONT_FILES = {
    "regular": "OpenSans-Regular.ttf",
    "semibold": "OpenSans-SemiBold.ttf",
    "bold": "OpenSans-Bold.ttf",
}

# Style presets: (weight, size as fraction of frame height, default position, draw box)
STYLES = {
    "title": ("bold", 0.085, "center", False),
    "subtitle": ("semibold", 0.048, "center", False),
    "cta": ("bold", 0.062, "center", True),
    "url": ("semibold", 0.042, "lower_third", True),
    "caption": ("semibold", 0.044, "bottom", True),
    "label": ("bold", 0.035, "top", True),
}


@lru_cache(maxsize=32)
def get_font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / FONT_FILES.get(weight, FONT_FILES["bold"])), size)


def _hex(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    color = (color or "#FFFFFF").lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16), alpha


def wrap_lines(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in (text or "").split("\n"):
        words, current = paragraph.split(), ""
        for word in words:
            trial = f"{current} {word}".strip()
            if font.getlength(trial) <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def render_overlay(
    width: int,
    height: int,
    text: str,
    style: str = "title",
    position: str | float | None = None,
    color: str = "#FFFFFF",
    box_color: str = "#000000",
    box_opacity: float = 0.55,
    accent_color: str | None = None,
    scale: float = 1.0,
    align: str = "center",
) -> bytes:
    """Return an RGBA PNG (width x height) with `text` placed according to the style preset.

    align: center (default) | left | right — horizontal placement of the block, with a 4% frame margin.
    """
    weight, size_frac, default_pos, draw_box = STYLES.get(style, STYLES["title"])
    position = position or default_pos
    font = get_font(weight, max(12, int(height * size_frac * scale)))
    lines = wrap_lines(text, font, int(width * 0.82))
    ascent, descent = font.getmetrics()
    line_h = int((ascent + descent) * 1.12)
    text_w = int(max((font.getlength(line) for line in lines), default=0))
    text_h = line_h * len(lines)

    pad_x, pad_y = int(font.size * 0.6), int(font.size * 0.35)
    block_w, block_h = text_w + 2 * pad_x, text_h + 2 * pad_y
    margin = int(width * 0.04)
    x0 = {"left": margin, "right": width - margin - block_w}.get(align, (width - block_w) // 2)

    def line_x(line: str) -> int:
        line_w = int(font.getlength(line))
        if align == "left":
            return x0 + pad_x
        if align == "right":
            return x0 + block_w - pad_x - line_w
        return (width - line_w) // 2
    named = {
        "top": int(height * 0.07),
        "center": (height - block_h) // 2,
        "lower_third": int(height * 0.66) - block_h // 2,
        "bottom": int(height * 0.90) - block_h,
    }
    try:
        # A number places the block's vertical centre at that fraction of the frame height (e.g. "0.22").
        y0 = int(height * min(max(float(position), 0.05), 0.95)) - block_h // 2
    except (TypeError, ValueError):
        y0 = named.get(position, (height - block_h) // 2)

    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if draw_box or accent_color:
        box = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        fill = _hex(accent_color, 235) if accent_color else _hex(box_color, int(255 * box_opacity))
        ImageDraw.Draw(box).rounded_rectangle(
            (x0, y0, x0 + block_w, y0 + block_h), radius=int(font.size * 0.45), fill=fill
        )
        canvas = Image.alpha_composite(canvas, box)
    else:
        shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        for i, line in enumerate(lines):
            sdraw.text((line_x(line) + 3, y0 + pad_y + i * line_h + 3), line, font=font, fill=(0, 0, 0, 170))
        canvas = Image.alpha_composite(canvas, shadow.filter(ImageFilter.GaussianBlur(radius=max(2, font.size // 18))))

    draw = ImageDraw.Draw(canvas)
    for i, line in enumerate(lines):
        draw.text((line_x(line), y0 + pad_y + i * line_h), line, font=font, fill=_hex(color))

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def render_overlay_cropped(width: int, height: int, text: str, **kwargs) -> tuple[bytes, int, int]:
    """Same as render_overlay but cropped to the visible block; returns (png, x, y) for placement.

    Small overlays keep ffmpeg's memory low (full-frame RGBA layers at 1080p can exhaust a 2 GB instance).
    """
    full = Image.open(io.BytesIO(render_overlay(width, height, text, **kwargs)))
    box = full.getbbox()
    if not box:
        box = (0, 0, 2, 2)
    pad = 8
    left, top = max(box[0] - pad, 0), max(box[1] - pad, 0)
    right, bottom = min(box[2] + pad, width), min(box[3] + pad, height)
    # Even offsets/sizes avoid chroma subsampling edge artifacts.
    left, top = left - left % 2, top - top % 2
    right, bottom = right - (right - left) % 2, bottom - (bottom - top) % 2
    out = io.BytesIO()
    full.crop((left, top, right, bottom)).save(out, format="PNG")
    return out.getvalue(), left, top
