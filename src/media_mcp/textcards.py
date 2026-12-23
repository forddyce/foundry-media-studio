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


def render_motion_card(
    width: int,
    height: int,
    headline: str,
    subtitle: str = "",
    items: list[str] | None = None,
    card_style: str = "title_card",
    bg_color: str = "#0B1220",
    accent_color: str = "#0F6CBD",
    text_color: str = "#FFFFFF",
) -> bytes:
    """Render a deterministic full-frame motion-graphic slate (title_card | callout | map) as PNG ($0 AI cost)."""
    bg = _hex(bg_color)[:3]
    acc = _hex(accent_color)[:3]
    fg = _hex(text_color)[:3]
    muted = (int(fg[0] * 0.72 + bg[0] * 0.28), int(fg[1] * 0.72 + bg[1] * 0.28), int(fg[2] * 0.72 + bg[2] * 0.28))

    # Subtle vertical gradient backdrop (fast 1xH strip resized)
    bottom_c = (min(255, int(bg[0] * 0.78 + acc[0] * 0.22)), min(255, int(bg[1] * 0.78 + acc[1] * 0.22)), min(255, int(bg[2] * 0.78 + acc[2] * 0.22)))
    strip = Image.new("RGB", (1, height))
    strip.putdata([
        (
            int(bg[0] + (bottom_c[0] - bg[0]) * y / max(height - 1, 1)),
            int(bg[1] + (bottom_c[1] - bg[1]) * y / max(height - 1, 1)),
            int(bg[2] + (bottom_c[2] - bg[2]) * y / max(height - 1, 1)),
        )
        for y in range(height)
    ])
    canvas = strip.resize((width, height)).convert("RGBA")

    # Soft ambient accent glow in top-right corner
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gr = int(min(width, height) * 0.55)
    ImageDraw.Draw(glow).ellipse((width - gr, -gr // 2, width + gr // 2, gr), fill=(*acc, 68))
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(radius=max(24, gr // 5))))
    draw = ImageDraw.Draw(canvas)

    style = (card_style or "title_card").strip().lower()
    pad_x = int(width * 0.08)
    min_dim = min(width, height)

    if style == "map" and items:
        title_font = get_font("bold", max(24, int(min_dim * 0.068)))
        sub_font = get_font("semibold", max(16, int(min_dim * 0.036)))
        stop_font = get_font("semibold", max(16, int(min_dim * 0.034)))

        title_lines = wrap_lines(headline, title_font, width - 2 * pad_x)
        y = int(height * 0.14)
        for line in title_lines:
            lw = int(title_font.getlength(line))
            draw.text(((width - lw) // 2, y), line, font=title_font, fill=fg)
            y += int(title_font.size * 1.2)
        if subtitle:
            sub_lines = wrap_lines(subtitle, sub_font, width - 2 * pad_x)
            y += int(min_dim * 0.015)
            for line in sub_lines:
                lw = int(sub_font.getlength(line))
                draw.text(((width - lw) // 2, y), line, font=sub_font, fill=muted)
                y += int(sub_font.size * 1.25)

        stops = [str(s) for s in items[:8]]
        vertical = height > width
        node_r = max(10, int(min_dim * 0.018))
        if vertical:
            line_x = int(width * 0.24)
            y_start, y_end = max(y + int(height * 0.06), int(height * 0.34)), int(height * 0.84)
            draw.line((line_x, y_start, line_x, y_end), fill=(*acc, 210), width=max(4, node_r // 2))
            step = (y_end - y_start) / max(len(stops) - 1, 1)
            for i, stop in enumerate(stops):
                cy = int(y_start + i * step)
                draw.ellipse((line_x - node_r, cy - node_r, line_x + node_r, cy + node_r), fill=acc, outline=fg, width=3)
                draw.text((line_x + node_r * 2, cy - int(stop_font.size * 0.6)), stop, font=stop_font, fill=fg)
        else:
            line_y = int(height * 0.62)
            x_start, x_end = int(width * 0.12), int(width * 0.88)
            draw.line((x_start, line_y, x_end, line_y), fill=(*acc, 210), width=max(4, node_r // 2))
            step = (x_end - x_start) / max(len(stops) - 1, 1)
            for i, stop in enumerate(stops):
                cx = int(x_start + i * step)
                draw.ellipse((cx - node_r, line_y - node_r, cx + node_r, line_y + node_r), fill=acc, outline=fg, width=3)
                lw = int(stop_font.getlength(stop))
                ly = line_y + node_r * 2 if i % 2 == 0 else line_y - node_r * 2 - int(stop_font.size * 1.2)
                draw.text((max(pad_x // 2, min(width - lw - pad_x // 2, cx - lw // 2)), ly), stop, font=stop_font, fill=fg)

    elif style == "callout":
        head_font = get_font("bold", max(26, int(min_dim * 0.08)))
        sub_font = get_font("semibold", max(18, int(min_dim * 0.042)))
        item_font = get_font("regular", max(16, int(min_dim * 0.036)))

        bar_w = max(8, int(min_dim * 0.012))
        y = int(height * 0.18)
        draw.rounded_rectangle((pad_x, y, pad_x + int(width * 0.12), y + bar_w), radius=bar_w // 2, fill=acc)
        y += bar_w + int(min_dim * 0.035)
        for line in wrap_lines(headline, head_font, width - 2 * pad_x):
            draw.text((pad_x, y), line, font=head_font, fill=fg)
            y += int(head_font.size * 1.18)
        if subtitle:
            y += int(min_dim * 0.02)
            for line in wrap_lines(subtitle, sub_font, width - 2 * pad_x):
                draw.text((pad_x, y), line, font=sub_font, fill=muted)
                y += int(sub_font.size * 1.28)
        if items:
            y += int(min_dim * 0.04)
            dot_r = max(5, int(min_dim * 0.008))
            for item in items[:5]:
                draw.ellipse((pad_x, y + int(item_font.size * 0.4), pad_x + dot_r * 2, y + int(item_font.size * 0.4) + dot_r * 2), fill=acc)
                for line in wrap_lines(str(item), item_font, width - 2 * pad_x - dot_r * 4):
                    draw.text((pad_x + dot_r * 4, y), line, font=item_font, fill=fg)
                    y += int(item_font.size * 1.32)
                y += int(min_dim * 0.012)

    else:  # title_card
        head_font = get_font("bold", max(28, int(min_dim * 0.088)))
        sub_font = get_font("semibold", max(18, int(min_dim * 0.042)))
        h_lines = wrap_lines(headline, head_font, width - 2 * pad_x)
        s_lines = wrap_lines(subtitle, sub_font, width - 2 * pad_x) if subtitle else []
        total_h = len(h_lines) * int(head_font.size * 1.18) + (int(min_dim * 0.06) + len(s_lines) * int(sub_font.size * 1.28) if s_lines else 0)
        y = max(int(height * 0.14), (height - total_h) // 2)
        for line in h_lines:
            lw = int(head_font.getlength(line))
            draw.text(((width - lw) // 2, y), line, font=head_font, fill=fg)
            y += int(head_font.size * 1.18)
        rule_w = int(width * 0.14)
        rule_h = max(6, int(min_dim * 0.009))
        y += int(min_dim * 0.025)
        draw.rounded_rectangle(((width - rule_w) // 2, y, (width + rule_w) // 2, y + rule_h), radius=rule_h // 2, fill=acc)
        if s_lines:
            y += rule_h + int(min_dim * 0.03)
            for line in s_lines:
                lw = int(sub_font.getlength(line))
                draw.text(((width - lw) // 2, y), line, font=sub_font, fill=muted)
                y += int(sub_font.size * 1.28)

    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG")
    return out.getvalue()
