"""Contact sheet: a labeled grid of storyboard variants so the user can pick references by label (e.g. S2-B)."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from . import imaging
from .textcards import get_font

BACKGROUND = (17, 19, 24)
BADGE = (79, 157, 255)


def build(rows: list[dict], cell_width: int = 440, gap: int = 18) -> bytes:
    """rows: [{"title": "S1 · Hook", "cells": [{"label": "S1-A", "image": bytes}, ...]}] -> JPEG bytes."""
    if not rows:
        raise ValueError("No storyboard rows to render.")
    columns = max(len(r["cells"]) for r in rows)
    first = imaging.open_image(rows[0]["cells"][0]["image"])
    cell_height = int(cell_width * first.height / first.width)
    title_font, badge_font = get_font("bold", 26), get_font("bold", 22)
    header_h = 44
    width = gap + columns * (cell_width + gap)
    height = gap + len(rows) * (header_h + cell_height + gap)

    sheet = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    y = gap
    for row in rows:
        draw.text((gap, y + 6), row.get("title", ""), font=title_font, fill=(235, 238, 245))
        y += header_h
        for col, cell in enumerate(row["cells"]):
            x = gap + col * (cell_width + gap)
            thumb = imaging.open_image(cell["image"]).convert("RGB")
            thumb = thumb.resize((cell_width, cell_height), Image.LANCZOS)
            sheet.paste(thumb, (x, y))
            label = cell["label"]
            tw = int(badge_font.getlength(label))
            draw.rounded_rectangle((x + 10, y + 10, x + 10 + tw + 24, y + 10 + 36), radius=8, fill=BADGE)
            draw.text((x + 22, y + 13), label, font=badge_font, fill=(255, 255, 255))
        y += cell_height + gap

    out = io.BytesIO()
    sheet.save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue()
